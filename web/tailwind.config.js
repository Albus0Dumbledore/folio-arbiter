/** @type {import('tailwindcss').Config} */
export default {
  darkMode: "class",
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      fontFamily: {
        sans: [
          "Inter",
          "-apple-system",
          "BlinkMacSystemFont",
          '"SF Pro Text"',
          '"Segoe UI"',
          '"Microsoft YaHei"',
          "Roboto",
          "sans-serif",
        ],
        mono: [
          '"JetBrains Mono"',
          '"Fira Code"',
          "ui-monospace",
          "SFMono-Regular",
          "Menlo",
          "monospace",
        ],
        script: ['"Caveat"', '"Segoe Script"', '"Bradley Hand"', "cursive"],
      },
      colors: {
        canvas: {
          DEFAULT: "#F8FAFC",
          dark: "#0B1120",
        },
        surface: {
          DEFAULT: "#FFFFFF",
          dark: "#111827",
        },
        line: {
          DEFAULT: "#E2E8F0",
          dark: "#1E293B",
        },
        ink: {
          DEFAULT: "#0F172A",
          muted: "#64748B",
          dark: "#F1F5F9",
        },
        profit: {
          DEFAULT: "#059669",
          soft: "#E6F4EA",
          darkSoft: "rgba(5, 150, 105, 0.16)",
        },
        loss: {
          DEFAULT: "#E11D48",
          soft: "#FCE8E6",
          darkSoft: "rgba(225, 29, 72, 0.16)",
        },
        warn: {
          DEFAULT: "#D97706",
          soft: "#FEF3C7",
          darkSoft: "rgba(217, 119, 6, 0.16)",
        },
      },
      borderRadius: {
        card: "12px",
      },
      boxShadow: {
        card: "0 1px 2px 0 rgba(15, 23, 42, 0.04)",
      },
    },
  },
  plugins: [],
};
