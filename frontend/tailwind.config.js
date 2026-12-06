/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,ts,jsx,tsx}'],
  theme: {
    extend: {
      colors: {
        surface: { 0: '#0a0e17', 1: '#111827', 2: '#1f2937', 3: '#374151' },
        accent: { DEFAULT: '#3b82f6', hover: '#2563eb' },
        success: '#10b981',
        warning: '#f59e0b',
        danger: '#ef4444',
      },
    },
  },
  plugins: [],
}