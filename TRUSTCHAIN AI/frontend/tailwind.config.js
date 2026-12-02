/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        ivory: '#F7F5EF',
        cream: '#FCFBF8',
        navy: {
          DEFAULT: '#23354D',
          dark: '#19273A',
          light: '#2F4663',
        },
        charcoal: '#1B263B',
        slateMuted: '#526075',
        beigeBorder: '#E7E2D8',
        accent: {
          blue: '#4A6FA5',
          softBlue: '#5B8DBE',
          teal: '#2E8B8B',
          green: '#3A8E6B',
          terracotta: '#C8644B',
          mustard: '#D49A35',
        },
      },
      fontFamily: {
        sans: ['"Plus Jakarta Sans"', '"Inter"', 'system-ui', '-apple-system', 'sans-serif'],
        mono: ['"JetBrains Mono"', 'ui-monospace', 'SFMono-Regular', 'monospace'],
      },
      boxShadow: {
        card: '0 1px 3px rgba(27, 38, 59, 0.05), 0 1px 2px rgba(27, 38, 59, 0.03)',
        cardHover: '0 8px 24px -4px rgba(27, 38, 59, 0.08), 0 2px 6px -1px rgba(27, 38, 59, 0.04)',
      },
    },
  },
  plugins: [],
}
