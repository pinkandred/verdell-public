/** @type {import('tailwindcss').Config} */

function withVar(varName, rgbVarName) {
  return ({ opacityValue }) => {
    if (opacityValue !== undefined) {
      return `rgba(var(${rgbVarName}), ${opacityValue})`;
    }
    return `var(${varName})`;
  };
}

export default {
  content: [
    "./index.html",
    "./src/**/*.{js,ts,jsx,tsx}",
  ],
  darkMode: ['class', '[data-appearance="dark"]'],
  theme: {
    extend: {
      colors: {
        verdell: {
          // Chassis / Outer casing peach & blush family
          chassis: {
            DEFAULT: withVar('--vd-chassis', '--vd-chassis-rgb'),
            light: 'var(--vd-chassis-light)',
            warm: 'var(--vd-chassis-warm)',
            deep: 'var(--vd-chassis-deep)',
            dark: 'var(--vd-chassis-dark)',
            border: withVar('--vd-chassis-border', '--vd-chassis-border-rgb'),
          },
          // Primary Cream Working Surface (Warm Oatmeal / Biscuit / Neutral Surface)
          cream: {
            DEFAULT: withVar('--vd-cream', '--vd-cream-rgb'),
            light: 'var(--vd-cream-light)',
            surface: 'var(--vd-cream-surface)',
            warm: 'var(--vd-cream-warm)',
            border: withVar('--vd-cream-border', '--vd-chocolate-rgb'),
            grid: 'var(--vd-cream-grid)',
            gridLine: 'var(--vd-cream-grid-line)',
          },
          // Dark Chocolate linework, typography, structure
          chocolate: {
            DEFAULT: withVar('--vd-chocolate', '--vd-chocolate-rgb'),
            light: 'var(--vd-chocolate-light)',
            dark: 'var(--vd-chocolate-dark)',
            border: withVar('--vd-chocolate-border', '--vd-chocolate-rgb'),
            muted: 'var(--vd-chocolate-muted)',
            faint: 'var(--vd-chocolate-faint)',
            subtle: 'var(--vd-chocolate-subtle)',
          },
          // Dusty Coral accent & primary action buttons
          coral: {
            DEFAULT: withVar('--vd-coral', '--vd-coral-rgb'),
            light: 'var(--vd-coral-light)',
            dark: 'var(--vd-coral-dark)',
            hover: 'var(--vd-coral-hover)',
            faint: 'var(--vd-coral-faint)',
          },
          // Mustard / Gold for selection & current Chapter
          mustard: {
            DEFAULT: withVar('--vd-mustard', '--vd-mustard-rgb'),
            light: 'var(--vd-mustard-light)',
            dark: 'var(--vd-mustard-dark)',
            hover: 'var(--vd-mustard-hover)',
            faint: 'var(--vd-mustard-faint)',
          },
          // Powder Blue for progress & informational accents
          powder: {
            DEFAULT: withVar('--vd-powder', '--vd-powder-rgb'),
            light: 'var(--vd-powder-light)',
            dark: 'var(--vd-powder-dark)',
            faint: 'var(--vd-powder-faint)',
          },
          // Seafoam for completion, success, closed states
          seafoam: {
            DEFAULT: withVar('--vd-seafoam', '--vd-seafoam-rgb'),
            light: 'var(--vd-seafoam-light)',
            dark: 'var(--vd-seafoam-dark)',
            bg: 'var(--vd-seafoam-bg)',
            faint: 'var(--vd-seafoam-faint)',
          },
          // Muted Lavender secondary accent
          lavender: {
            DEFAULT: withVar('--vd-lavender', '--vd-lavender-rgb'),
            light: 'var(--vd-lavender-light)',
            dark: 'var(--vd-lavender-dark)',
            faint: 'var(--vd-lavender-faint)',
          },
          // Ink typography mappings for compatibility
          ink: {
            DEFAULT: withVar('--vd-ink', '--vd-ink-rgb'),
            secondary: 'var(--vd-ink-secondary)',
            muted: 'var(--vd-ink-muted)',
            faint: 'var(--vd-ink-faint)',
            border: 'var(--vd-ink-border)',
          },
          body: 'var(--vd-body-bg)',
        },
      },
      fontFamily: {
        display: ['Cinzel', 'serif'],
        serif: ['Newsreader', 'Georgia', 'serif'],
        sans: ['"Plus Jakarta Sans"', 'system-ui', 'sans-serif'],
        mono: ['ui-monospace', 'SFMono-Regular', 'Menlo', 'Monaco', 'Consolas', 'monospace'],
      },
      letterSpacing: {
        'ultra-wide': '0.28em',
        'wide-caps': '0.15em',
      },
      boxShadow: {
        'instrument': '0 1.5px 0 0 rgba(var(--vd-chocolate-rgb), 0.12), inset 0 1px 0 0 rgba(255, 255, 255, 0.4)',
        'instrument-active': 'inset 0 2px 3px 0 rgba(var(--vd-chocolate-rgb), 0.25)',
        'panel': '0 4px 14px rgba(var(--vd-chocolate-rgb), 0.1)',
        'bezel': 'inset 0 0 0 1.5px var(--vd-chocolate-border), 0 4px 20px rgba(0, 0, 0, 0.15)',
        'outer-bezel': '0 0 0 4px var(--vd-chocolate-border), 0 8px 30px rgba(var(--vd-chocolate-rgb), 0.25)',
      },
      transitionDuration: {
        '150': '150ms',
        '200': '200ms',
      },
    },
  },
  plugins: [],
};
