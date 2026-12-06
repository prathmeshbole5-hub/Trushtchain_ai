import asyncio
import uuid
from datetime import datetime, timezone
from typing import Any, Optional
from sqlalchemy.orm import Session
from app.core.config import settings
from app.database.session import SessionLocal
from app.models.audit import Audit, DocumentChunk
from app.models.investigation import Investigation, InvestigationDocument
from app.models.orchestrator import (
    AgentDisagreement,
    AgentFinding,
    InvestigationPlan,
    InvestigationPlanTask,
)
from app.services.agents.base_agent import AgentOutputContract
from app.services.agents.specialist_agents import AGENT_REGISTRY
from app.services.domains.domain_classifier import domain_classifier
from app.services.integrity_service import integrity_service
from app.services.investigation_event_service import investigation_event_service
from app.services.orchestrator.adversarial_verifier import adversarial_verifier
from app.services.orchestrator.consensus_engine import consensus_engine
from app.services.orchestrator.memory_service import memory_service
from app.services.streaming_service import streaming_service


class OrchestratorService:
    """
    Central Multi-Agent Investigation Orchestrator:
    - Generates DAG execution plans (manual | assisted | autonomous)
    - Executes domain-relevant specialist agents sequentially & in parallel
    - Runs adversarial verification & preserves disagreements
    - Supports pause, resume, cancel, and bounded execution limits
    """

    def __init__(self) -> None:
        self._pause_flags: set[str] = set()
        self._cancel_flags: set[str] = set()
        self._running_tasks: dict[str, asyncio.Task] = {}

    async def create_plan(
        self,
        db: Session,
        organization_id: str,
        investigation: Investigation,
        mode: str = "assisted",
        requested_domains: Optional[list[str]] = None,
        requested_agents: Optional[list[str]] = None,
        max_agents: int = 7,
        max_execution_seconds: int = 180,
        actor_email: str = "system",
    ) -> InvestigationPlan:
        links = (
            db.query(InvestigationDocument)
            .filter(InvestigationDocument.investigation_id == investigation.id)
            .all()
        )
        audits = [db.query(Audit).filter(Audit.id == l.audit_id).first() for l in links]
        audits = [a for a in audits if a is not None]

        # Detect domains across documents if not explicitly provided
        domains = list(requested_domains or [])
        domains_auto_pending = False
        if not domains:
            has_chunks = any(
                db.query(DocumentChunk.id).filter(DocumentChunk.audit_id == a.id).first() is not None
                for a in audits
            )
            if not has_chunks:
                domains_auto_pending = True
                domains = ["business_operations"]
            else:
                detected_set: set[str] = set()
                for a in audits:
                    dc = domain_classifier.classify_audit(db, organization_id, a)
                    detected_set.update(dc.selected_domains or dc.detected_domains or [])
                domains = sorted(detected_set) or ["business_operations"]

        # Select relevant agents
        explicit_agents_only = bool(requested_agents)
        if requested_agents:
            chosen_agents = [a for a in requested_agents if a in AGENT_REGISTRY][:max_agents]
        else:
            chosen_agents = []
            if "financial" in domains:
                chosen_agents.append("financial_agent")
            if "legal_compliance" in domains:
                chosen_agents.append("legal_agent")
            if "scientific_research" in domains:
                chosen_agents.append("research_agent")
            chosen_agents.extend(["evidence_agent", "contradiction_agent", "risk_agent", "report_agent"])
            chosen_agents = chosen_agents[:max_agents]

        plan_id = f"PLN-{uuid.uuid4().hex[:8].upper()}"
        plan = InvestigationPlan(
            id=plan_id,
            organization_id=organization_id,
            investigation_id=investigation.id,
            mode=mode,
            status="approved" if mode == "autonomous" else "draft",
            selected_domains=domains,
            selected_agents=chosen_agents,
            execution_limits={
                "max_agents": max_agents,
                "max_execution_seconds": max_execution_seconds,
                "domains_auto_pending": domains_auto_pending,
                "explicit_agents_only": explicit_agents_only,
            },
            plan_summary=f"{mode.capitalize()} plan with {len(chosen_agents)} agent(s) across domains: {', '.join(domains)}.",
            created_by=actor_email,
            approved_by=actor_email if mode == "autonomous" else None,
            approved_at=datetime.now(timezone.utc) if mode == "autonomous" else None,
        )
        db.add(plan)

        # Build DAG tasks
        order = 1
        stage1_ids: list[str] = []
        for ag_id in chosen_agents:
            if ag_id in ("financial_agent", "legal_agent", "research_agent"):
                tid = f"TSK-{uuid.uuid4().hex[:8].upper()}"
                stage1_ids.append(tid)
                db.add(
                    InvestigationPlanTask(
                        id=tid,
                        organization_id=organization_id,
                        plan_id=plan_id,
                        investigation_id=investigation.id,
                        task_order=order,
                        stage_group=1,
                        agent_id=ag_id,
                        task_name=f"Run {AGENT_REGISTRY[ag_id].name}",
                        depends_on=[],
                        status="queued",
                    )
                )
                order += 1

        prev_ids = stage1_ids
        stage_num = 2
        for ag_id in ("evidence_agent", "contradiction_agent", "risk_agent", "report_agent"):
            if ag_id not in chosen_agents:
                continue
            tid = f"TSK-{uuid.uuid4().hex[:8].upper()}"
            db.add(
                InvestigationPlanTask(
                    id=tid,
                    organization_id=organization_id,
                    plan_id=plan_id,
                    investigation_id=investigation.id,
                    task_order=order,
                    stage_group=stage_num,
                    agent_id=ag_id,
                    task_name=f"Run {AGENT_REGISTRY[ag_id].name}",
                    depends_on=list(prev_ids),
                    status="queued",
                )
            )
            prev_ids = [tid]
            order += 1
            stage_num += 1

        try:
            with integrity_service.lock_scope_for_events(db, "investigation", investigation.id):
                db.flush()
                investigation_event_service.record_event(
                    db,
                    investigation.id,
                    "investigation_plan_created",
                    f"Created {mode} orchestration plan {plan_id} ({order - 1} tasks)",
                    actor=actor_email,
                    commit=False,
                )
                db.commit()
                db.refresh(plan)
        except Exception:
            db.rollback()
            raise
        await streaming_service.emit(
            investigation.id,
            "investigation_plan_created",
            {"plan_id": plan_id, "mode": mode, "agents": chosen_agents},
        )
        return plan

    async def start_plan(self, db: Session, plan: InvestigationPlan, actor_email: str) -> InvestigationPlan:
        self._pause_flags.discard(plan.investigation_id)
        self._cancel_flags.discard(plan.investigation_id)

        if plan.status == "draft":
            plan.status = "approved"
            plan.approved_by = actor_email
            plan.approved_at = datetime.now(timezone.utc)
            db.commit()
            await streaming_service.emit(
                plan.investigation_id,
                "investigation_plan_approved",
                {"plan_id": plan.id, "approved_by": actor_email},
            )

        if plan.investigation_id not in self._running_tasks:
            t = asyncio.create_task(self._run_plan_loop(plan.id))
            self._running_tasks[plan.investigation_id] = t
            t.add_done_callback(lambda _: self._running_tasks.pop(plan.investigation_id, None))

        return plan

    def pause(self, db: Session, plan: InvestigationPlan) -> None:
        self._pause_flags.add(plan.investigation_id)
        plan.status = "paused"
        db.commit()

    async def resume(self, db: Session, plan: InvestigationPlan, actor_email: str) -> None:
        self._pause_flags.discard(plan.investigation_id)
        plan.status = "running"
        db.commit()
        await self.start_plan(db, plan, actor_email)

    async def cancel(self, db: Session, plan: InvestigationPlan, actor_email: str) -> None:
        self._cancel_flags.add(plan.investigation_id)
        plan.status = "cancelled"
        tasks = (
            db.query(InvestigationPlanTask)
            .filter(InvestigationPlanTask.plan_id == plan.id, InvestigationPlanTask.status == "queued")
            .all()
        )
        for tk in tasks:
            tk.status = "cancelled"
        try:
            with integrity_service.lock_scope_for_events(db, "investigation", plan.investigation_id):
                db.flush()
                investigation_event_service.record_event(
                    db,
                    plan.investigation_id,
                    "investigation_cancelled",
                    f"Cancelled orchestration plan {plan.id}",
                    actor=actor_email,
                    commit=False,
                )
                db.commit()
        except Exception:
            db.rollback()
            raise
        await streaming_service.emit(plan.investigation_id, "investigation_cancelled", {"plan_id": plan.id})

    async def _run_plan_loop(self, plan_id: str) -> None:
        db = SessionLocal()
        inv_id: Optional[str] = None
        try:
            plan = db.query(InvestigationPlan).filter(InvestigationPlan.id == plan_id).first()
            if not plan:
                return
            inv_id = plan.investigation_id
            org_id = plan.organization_id
            limits = dict(plan.execution_limits or {})
            max_seconds = float(limits.get("max_execution_seconds", 180) or 180)
            started_monotonic = asyncio.get_running_loop().time()

            streaming_service.reset_audit_stream(inv_id)
            plan.status = "running"
            inv = db.query(Investigation).filter(Investigation.id == inv_id).first()
            if inv:
                inv.processing_status = "processing"
                inv.error_message = None
            db.commit()

            await streaming_service.emit(
                inv_id,
                "stage_started",
                {
                    "stage_key": "orchestrator_init",
                    "stage_name": "Initializing Multi-Agent Orchestrator",
                    "message": f"Starting {plan.mode} orchestration plan {plan.id}...",
                },
            )

            links = (
                db.query(InvestigationDocument)
                .filter(InvestigationDocument.investigation_id == inv_id)
                .order_by(InvestigationDocument.added_at.asc(), InvestigationDocument.id.asc())
                .all()
            )
            audits = [db.query(Audit).filter(Audit.id == l.audit_id).first() for l in links]
            audits = [a for a in audits if a is not None]

            if not audits:
                raise RuntimeError("No uploaded documents found for orchestration plan.")

            needs_base_pipeline = (
                (inv and inv.processing_status != "completed")
                or any(a.processing_status != "completed" for a in audits)
                or any(
                    db.query(DocumentChunk.id).filter(DocumentChunk.audit_id == a.id).first() is None
                    for a in audits
                )
            )
            if needs_base_pipeline:
                from app.services.investigation_service import investigation_service

                req_domains = (
                    None
                    if limits.get("domains_auto_pending")
                    else (list(plan.selected_domains) if plan.selected_domains else None)
                )
                await investigation_service.run_investigation_pipeline(
                    inv_id,
                    mode=plan.mode,
                    selected_domains=req_domains,
                    run_domain_engines=True,
                    create_assisted_plan=False,
                    reset_stream=False,
                    emit_terminal=False,
                    only_if_incomplete=True,
                    actor_email=plan.approved_by or "orchestrator",
                )
                db.expire_all()
                inv = db.query(Investigation).filter(Investigation.id == inv_id).first()
                audits = [db.query(Audit).filter(Audit.id == l.audit_id).first() for l in links]
                audits = [a for a in audits if a is not None]

            completed_audits = [a for a in audits if a.processing_status == "completed"]
            if not completed_audits or (inv and inv.processing_status == "failed"):
                err_detail = (inv.error_message if inv else None) or "Document processing failed before multi-agent orchestration."
                raise RuntimeError(err_detail)

            # Re-classify domains once document chunks actually exist (if deferred during plan creation)
            if limits.get("domains_auto_pending") and not limits.get("explicit_agents_only"):
                detected_set: set[str] = set()
                for a in completed_audits:
                    dc = domain_classifier.classify_audit(db, org_id, a)
                    detected_set.update(dc.selected_domains or dc.detected_domains or [])
                domains = sorted(detected_set) or ["business_operations"]
                limits["domains_auto_pending"] = False
                plan.selected_domains = domains
                plan.execution_limits = limits

                existing_tasks = (
                    db.query(InvestigationPlanTask)
                    .filter(InvestigationPlanTask.plan_id == plan_id)
                    .order_by(InvestigationPlanTask.task_order.asc())
                    .all()
                )
                existing_agent_ids = {t.agent_id for t in existing_tasks}
                max_agents = int(limits.get("max_agents", 7) or 7)
                domain_specialists: list[str] = []
                if "financial" in domains:
                    domain_specialists.append("financial_agent")
                if "legal_compliance" in domains:
                    domain_specialists.append("legal_agent")
                if "scientific_research" in domains:
                    domain_specialists.append("research_agent")

                added_stage1: list[InvestigationPlanTask] = []
                next_order = 1
                for ag_id in domain_specialists:
                    if ag_id not in existing_agent_ids and len(existing_agent_ids) + len(added_stage1) < max_agents:
                        tid = f"TSK-{uuid.uuid4().hex[:8].upper()}"
                        t_obj = InvestigationPlanTask(
                            id=tid,
                            organization_id=org_id,
                            plan_id=plan_id,
                            investigation_id=inv_id,
                            task_order=next_order,
                            stage_group=1,
                            agent_id=ag_id,
                            task_name=f"Run {AGENT_REGISTRY[ag_id].name}",
                            depends_on=[],
                            status="queued",
                        )
                        db.add(t_obj)
                        added_stage1.append(t_obj)
                        next_order += 1

                if added_stage1:
                    stage1_ids = [t.id for t in added_stage1]
                    for t in existing_tasks:
                        t.task_order = next_order
                        next_order += 1
                        if t.stage_group == 2 and not t.depends_on:
                            t.depends_on = stage1_ids
                    plan.selected_agents = [t.agent_id for t in added_stage1] + list(plan.selected_agents or [])
                    plan.plan_summary = (
                        f"{plan.mode.capitalize()} plan with {len(plan.selected_agents)} agent(s) "
                        f"across domains: {', '.join(domains)}."
                    )
                db.commit()
                await streaming_service.emit(
                    inv_id,
                    "investigation_plan_created",
                    {"plan_id": plan_id, "mode": plan.mode, "agents": plan.selected_agents, "domains": domains},
                )

            audit_ids = [a.id for a in completed_audits]
            prior_mem = memory_service.retrieve_relevant(db, org_id, limit=5)

            tasks = (
                db.query(InvestigationPlanTask)
                .filter(InvestigationPlanTask.plan_id == plan_id)
                .order_by(InvestigationPlanTask.stage_group.asc(), InvestigationPlanTask.task_order.asc())
                .all()
            )
            stages: dict[int, list[InvestigationPlanTask]] = {}
            for tk in tasks:
                if tk.status in ("queued", "paused"):
                    stages.setdefault(tk.stage_group, []).append(tk)

            db_sem = asyncio.Semaphore(1 if settings.DATABASE_URL.startswith("sqlite") else 4)

            async def _guarded_task(task_id_val: str) -> None:
                async with db_sem:
                    await self._run_single_task(
                        plan_id, task_id_val, org_id, inv_id, completed_audits, audit_ids, {"memory": prior_mem}
                    )

            for stage_num in sorted(stages.keys()):
                if inv_id in self._cancel_flags:
                    break
                if inv_id in self._pause_flags:
                    await streaming_service.emit(inv_id, "investigation_paused", {"plan_id": plan_id})
                    return

                elapsed = asyncio.get_running_loop().time() - started_monotonic
                if elapsed > max_seconds:
                    raise TimeoutError(f"Orchestration plan exceeded execution budget ({max_seconds:.0f}s).")

                coros = [_guarded_task(tk.id) for tk in stages[stage_num]]
                await asyncio.gather(*coros)

                # Check for inter-agent disagreements after each stage finishes
                new_disagreements = adversarial_verifier.detect_inter_agent_disagreements(db, org_id, inv_id, plan_id)
                for dis in new_disagreements:
                    await streaming_service.emit(
                        inv_id,
                        "disagreement_detected",
                        {"disagreement_id": dis.id, "description": dis.description, "type": dis.disagreement_type},
                    )

            db.expire_all()
            plan = db.query(InvestigationPlan).filter(InvestigationPlan.id == plan_id).first()
            inv = db.query(Investigation).filter(Investigation.id == inv_id).first()
            if plan and inv_id not in self._cancel_flags and inv_id not in self._pause_flags:
                final_tasks = (
                    db.query(InvestigationPlanTask)
                    .filter(InvestigationPlanTask.plan_id == plan_id)
                    .order_by(InvestigationPlanTask.task_order.asc())
                    .all()
                )
                failed_tasks = [t for t in final_tasks if t.status == "failed"]
                completed_tasks = [t for t in final_tasks if t.status == "completed"]
                consensus = consensus_engine.build_consensus(db, org_id, inv_id)

                if failed_tasks and not completed_tasks:
                    err_summary = "; ".join(
                        f"{t.agent_id}: {t.error_message or 'failed'}" for t in failed_tasks
                    )[:500]
                    plan.status = "failed"
                    plan.completed_at = datetime.now(timezone.utc)
                    if inv:
                        inv.processing_status = "failed"
                        inv.error_message = err_summary
                        inv.completed_at = datetime.now(timezone.utc)
                    with integrity_service.lock_scope_for_events(db, "investigation", inv_id):
                        investigation_event_service.record_event(
                            db,
                            inv_id,
                            "investigation_failed",
                            f"Orchestration plan {plan_id} failed: {err_summary}",
                            details=consensus,
                            commit=False,
                        )
                        db.commit()
                    await streaming_service.emit(
                        inv_id,
                        "investigation_failed",
                        {"plan_id": plan_id, "error": err_summary, "consensus": consensus},
                    )
                    return

                plan.status = "completed_with_errors" if failed_tasks else "completed"
                plan.completed_at = datetime.now(timezone.utc)
                if inv:
                    prev_sum = dict(inv.summary_data or {})
                    prev_sum["execution_mode"] = plan.mode
                    prev_sum["selected_domains"] = list(plan.selected_domains or prev_sum.get("selected_domains") or [])
                    prev_sum["orchestration"] = consensus
                    inv.summary_data = prev_sum
                    # Align consolidated assessment without overwriting worse cross-doc concerns
                    cons_ass = consensus.get("consolidated_assessment")
                    if cons_ass == "Significant concerns" or (not inv.assessment):
                        inv.assessment = cons_ass
                    elif cons_ass == "Review required" and inv.assessment == "Evidence-supported":
                        inv.assessment = "Review required"
                    inv.processing_status = "completed"
                    inv.completed_at = datetime.now(timezone.utc)
                    if failed_tasks:
                        inv.error_message = "; ".join(
                            f"{t.agent_id}: {t.error_message or 'failed'}" for t in failed_tasks
                        )[:500]
                try:
                    with integrity_service.lock_scope_for_events(db, "investigation", inv_id):
                        db.flush()
                        investigation_event_service.record_event(
                            db,
                            inv_id,
                            "investigation_completed",
                            f"Orchestration plan {plan_id} finished ({plan.status}).",
                            details=consensus,
                            commit=False,
                        )
                        db.commit()
                except Exception:
                    db.rollback()
                    raise
                await streaming_service.emit(
                    inv_id,
                    "investigation_completed",
                    {"plan_id": plan_id, "status": plan.status, "consensus": consensus},
                )
        except Exception as exc:
            db.rollback()
            err_msg = str(exc) or type(exc).__name__
            if inv_id:
                plan_obj = db.query(InvestigationPlan).filter(InvestigationPlan.id == plan_id).first()
                if plan_obj:
                    plan_obj.status = "failed"
                    plan_obj.completed_at = datetime.now(timezone.utc)
                    queued_tasks = (
                        db.query(InvestigationPlanTask)
                        .filter(
                            InvestigationPlanTask.plan_id == plan_id,
                            InvestigationPlanTask.status.in_(("queued", "running")),
                        )
                        .all()
                    )
                    for qt in queued_tasks:
                        qt.status = "failed"
                        qt.error_message = qt.error_message or err_msg
                        qt.completed_at = datetime.now(timezone.utc)
                inv_obj = db.query(Investigation).filter(Investigation.id == inv_id).first()
                if inv_obj:
                    inv_obj.processing_status = "failed"
                    inv_obj.error_message = err_msg
                    inv_obj.completed_at = datetime.now(timezone.utc)
                db.commit()
                await streaming_service.emit(
                    inv_id,
                    "investigation_failed",
                    {"plan_id": plan_id, "error": err_msg},
                )
        finally:
            db.close()

    async def _run_single_task(
        self,
        plan_id: str,
        task_id: str,
        org_id: str,
        inv_id: str,
        audits: list[Audit],
        audit_ids: list[str],
        prior_context: dict[str, Any],
    ) -> None:
        db = SessionLocal()
        try:
            tk = db.query(InvestigationPlanTask).filter(InvestigationPlanTask.id == task_id).first()
            if not tk:
                return
            agent = AGENT_REGISTRY.get(tk.agent_id)
            if not agent:
                tk.status = "failed"
                tk.error_message = f"Unknown agent {tk.agent_id}"
                db.commit()
                return

            tk.status = "running"
            tk.started_at = datetime.now(timezone.utc)
            db.commit()
            await streaming_service.emit(
                inv_id,
                "agent_task_started",
                {"task_id": tk.id, "agent_id": tk.agent_id, "task_name": tk.task_name},
            )

            output: AgentOutputContract = await agent.execute(db, org_id, inv_id, tk.id, audits, prior_context)
            # Validate contract explicitly
            AgentOutputContract.model_validate(output.model_dump())

            for f_in in output.findings:
                af = AgentFinding(
                    id=f"AGF-{uuid.uuid4().hex[:8].upper()}",
                    organization_id=org_id,
                    investigation_id=inv_id,
                    plan_id=plan_id,
                    task_id=tk.id,
                    agent_id=tk.agent_id,
                    finding_code=f_in.finding_code,
                    category=f_in.category,
                    description=f_in.description,
                    evidence_references=f_in.evidence_references,
                    document_references=f_in.document_references,
                    source_references=f_in.source_references,
                    verification_status=f_in.verification_status,
                    confidence=f_in.confidence,
                    uncertainty=f_in.uncertainty,
                    limitations=f_in.limitations,
                    recommended_action=f_in.recommended_action,
                )
                db.add(af)
                db.commit()
                db.refresh(af)

                await streaming_service.emit(
                    inv_id,
                    "agent_finding_created",
                    {"finding_id": af.id, "agent_id": af.agent_id, "code": af.finding_code, "description": af.description[:140]},
                )

                # Adversarial verification on every specialist finding
                ver, disagreement = await adversarial_verifier.verify_finding(db, org_id, inv_id, af, audit_ids)
                await streaming_service.emit(
                    inv_id,
                    "verification_completed",
                    {"finding_id": af.id, "outcome": ver.outcome},
                )
                if disagreement:
                    await streaming_service.emit(
                        inv_id,
                        "disagreement_detected",
                        {"disagreement_id": disagreement.id, "description": disagreement.description},
                    )
                if ver.outcome == "Verified by evidence":
                    memory_service.record_memory(
                        db, org_id, inv_id, af.category, af.description,
                        source_document=(af.document_references or [None])[0],
                        verification_status=ver.outcome,
                    )

            tk.status = "completed"
            tk.output_summary = output.summary
            tk.completed_at = datetime.now(timezone.utc)
            db.commit()
            await streaming_service.emit(
                inv_id,
                "agent_task_completed",
                {"task_id": tk.id, "agent_id": tk.agent_id, "summary": output.summary},
            )
        except Exception as exc:
            db.rollback()
            tk = db.query(InvestigationPlanTask).filter(InvestigationPlanTask.id == task_id).first()
            if tk:
                tk.status = "failed"
                tk.error_message = str(exc)
                tk.completed_at = datetime.now(timezone.utc)
                db.commit()
            await streaming_service.emit(inv_id, "agent_task_failed", {"task_id": task_id, "error": str(exc)})
        finally:
            db.close()


orchestrator_service = OrchestratorService()
