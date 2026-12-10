/** @type {import('tailwindcss').Config} */
export default {
  content: ['./index.html', './src/**/*.{js,jsx}'],
  darkMode: 'class',
  theme: {
    extend: {
      colors: {
        canvas: '#f7f3fa',
        surface: '#f9f5fc',
        track: '#eee4f4',
        line: '#e2d5eb',
        outline: '#a68db8',
        ink: '#2b1d37',
        muted: '#695674',
        accent: '#6537a2',
        'accent-hover': '#4f2a82',
        highlight: '#963f2d'
      }
    }
  },
  plugins: []
};

