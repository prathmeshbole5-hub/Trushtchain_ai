import React, { useEffect, useState } from 'react';
import { Send, Trash2, BookOpen, Loader2, ShieldCheck, Info } from 'lucide-react';
import { investigationApi } from '../../services/investigationApi';
import { ChatConversation } from '../../types/investigation';

interface AuditAssistantViewProps {
  scopeType: 'investigation' | 'audit';
  scopeId: string;
  documents?: { audit_id: string; document_filename: string }[];
  onOpenCitation?: (auditId: string, page: number) => void;
}

const SUGGESTED_QUESTIONS = [
  'What are the biggest issues in this report?',
  'Which claims are unverified or need review?',
  'What evidence supports the financial or savings figures?',
  'Which important documents or details are missing?',
  'What should be reviewed before approving this report?',
];

export const AuditAssistantView: React.FC<AuditAssistantViewProps> = ({
  scopeType,
  scopeId,
  documents,
  onOpenCitation,
}) => {
  const [conv, setConv] = useState<ChatConversation | null>(null);
  const [question, setQuestion] = useState('');
  const [docFilter, setDocFilter] = useState<string>('');
  const [sending, setSending] = useState(false);
  const [loading, setLoading] = useState(true);

  useEffect(() => {
    let active = true;
    investigationApi
      .getChat(scopeType, scopeId)
      .then((res) => {
        if (active) setConv(res);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [scopeType, scopeId]);

  const handleAsk = async (qText?: string) => {
    const text = (qText ?? question).trim();
    if (!text || sending) return;
    setSending(true);
    if (!qText) setQuestion('');
    try {
      const updated = await investigationApi.askChat(
        scopeType,
        scopeId,
        text,
        docFilter || undefined
      );
      setConv(updated);
    } finally {
      setSending(false);
    }
  };

  const handleClear = async () => {
    await investigationApi.clearChat(scopeType, scopeId);
    setConv((prev) => (prev ? { ...prev, messages: [] } : prev));
  };

  return (
    <div className="rounded-xl border border-[#E7E2D8] bg-white shadow-card overflow-hidden">
      {/* Header */}
      <div className="flex flex-wrap items-center justify-between gap-3 border-b border-[#E7E2D8] bg-[#FCFBF8] px-5 py-3.5">
        <div className="flex items-center gap-2.5">
          <div className="flex h-8 w-8 items-center justify-center rounded-lg bg-[#23354D] text-white">
            <ShieldCheck className="h-4 w-4" />
          </div>
          <div>
            <h3 className="text-sm font-bold text-[#1B263B]">TrustChain Audit Assistant</h3>
            <p className="text-[11px] text-[#526075]">
              Grounded in retrieved claims, evidence excerpts, and audit findings
            </p>
          </div>
        </div>
        <div className="flex items-center gap-2">
          {documents && documents.length > 1 && (
            <select
              value={docFilter}
              onChange={(e) => setDocFilter(e.target.value)}
              className="rounded-lg border border-[#E0D9CC] bg-white px-2.5 py-1.5 text-xs text-[#1B263B]"
            >
              <option value="">Entire Investigation</option>
              {documents.map((d) => (
                <option key={d.audit_id} value={d.audit_id}>
                  {d.document_filename}
                </option>
              ))}
            </select>
          )}
          <button
            onClick={handleClear}
            className="inline-flex items-center gap-1 rounded-lg border border-[#E0D9CC] bg-white px-2.5 py-1.5 text-xs font-medium text-[#526075] hover:text-[#C8644B]"
          >
            <Trash2 className="h-3.5 w-3.5" />
            Clear
          </button>
        </div>
      </div>

      {/* Messages Area */}
      <div className="h-[420px] overflow-y-auto bg-[#F7F5EF]/50 p-5 space-y-4">
        {loading ? (
          <div className="h-32 animate-pulse rounded-lg bg-white" />
        ) : conv && conv.messages.length > 0 ? (
          conv.messages.map((m) => (
            <div
              key={m.id}
              className={`flex ${m.role === 'user' ? 'justify-end' : 'justify-start'}`}
            >
              <div
                className={`max-w-2xl rounded-2xl px-4 py-3 text-sm ${
                  m.role === 'user'
                    ? 'bg-[#23354D] text-white'
                    : 'border border-[#E7E2D8] bg-white text-[#1B263B] shadow-sm'
                }`}
              >
                <p className="whitespace-pre-line leading-relaxed">{m.content}</p>

                {m.citations && m.citations.length > 0 && (
                  <div className="mt-3 border-t border-[#F0ECE3] pt-2.5 space-y-1.5">
                    <p className="text-[11px] font-semibold uppercase tracking-wider text-[#526075]">
                      Grounded Citations
                    </p>
                    <div className="flex flex-wrap gap-1.5">
                      {m.citations.map((cit, idx) => (
                        <button
                          key={idx}
                          type="button"
                          onClick={() =>
                            cit.page_number && onOpenCitation?.(cit.audit_id, cit.page_number)
                          }
                          className="inline-flex items-center gap-1 rounded-md border border-[#DCE5EE] bg-[#F7FAFC] px-2 py-1 text-[11px] font-medium text-[#355A8A] hover:bg-[#EAF1F8]"
                        >
                          <BookOpen className="h-3 w-3" />
                          {cit.document_name} (p.{cit.page_number ?? '?'})
                        </button>
                      ))}
                    </div>
                  </div>
                )}

                {m.limitations && (
                  <p className="mt-2 flex items-start gap-1.5 text-[11px] text-[#64748B]">
                    <Info className="mt-0.5 h-3 w-3 shrink-0" />
                    {m.limitations}
                  </p>
                )}
              </div>
            </div>
          ))
        ) : (
          <div className="flex h-full flex-col items-center justify-center text-center">
            <p className="text-sm font-semibold text-[#1B263B]">
              Ask a question about your audited documents
            </p>
            <p className="mt-1 max-w-md text-xs text-[#526075]">
              Every answer is grounded in extracted claims, evidence excerpts, and detected contradictions.
            </p>
            <div className="mt-4 flex flex-wrap justify-center gap-2 max-w-xl">
              {SUGGESTED_QUESTIONS.map((sq) => (
                <button
                  key={sq}
                  onClick={() => handleAsk(sq)}
                  className="rounded-full border border-[#DCE5EE] bg-white px-3 py-1.5 text-xs font-medium text-[#23354D] hover:bg-[#EAF1F8]"
                >
                  {sq}
                </button>
              ))}
            </div>
          </div>
        )}
        {sending && (
          <div className="flex items-center gap-2 text-xs text-[#526075]">
            <Loader2 className="h-4 w-4 animate-spin text-[#2E8B8B]" />
            Retrieving grounded evidence and synthesizing response...
          </div>
        )}
      </div>

      {/* Input Bar */}
      <form
        onSubmit={(e) => {
          e.preventDefault();
          handleAsk();
        }}
        className="flex items-center gap-2 border-t border-[#E7E2D8] bg-white p-3"
      >
        <input
          type="text"
          value={question}
          onChange={(e) => setQuestion(e.target.value)}
          placeholder="Ask about claims, conflicting figures, missing documents, or approval readiness..."
          className="flex-1 rounded-lg border border-[#E0D9CC] bg-[#FCFBF8] px-3.5 py-2 text-sm text-[#1B263B] focus:border-[#4A6FA5] focus:outline-none"
        />
        <button
          type="submit"
          disabled={!question.trim() || sending}
          className="inline-flex items-center gap-1.5 rounded-lg bg-[#23354D] px-4 py-2 text-sm font-semibold text-white hover:bg-[#19273A] disabled:opacity-50"
        >
          <Send className="h-4 w-4" />
          Ask
        </button>
      </form>
    </div>
  );
};
