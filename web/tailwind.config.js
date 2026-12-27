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
      },
      colors: {
        canvas: {
          DEFAULT: "#0B1120",
          elevated: "#0F172A",
        },
        surface: {
          DEFAULT: "#111827",
          hover: "#1E293B",
        },
        line: {
          DEFAULT: "#1E293B",
          strong: "#334155",
        },
        ink: {
          DEFAULT: "#F1F5F9",
          muted: "#94A3B8",
          dim: "#64748B",
        },
        profit: {
          DEFAULT: "#10B981",
          soft: "rgba(16, 185, 129, 0.16)",
        },
        loss: {
          DEFAULT: "#F43F5E",
          soft: "rgba(244, 63, 94, 0.16)",
        },
        warn: {
          DEFAULT: "#F59E0B",
          soft: "rgba(245, 158, 11, 0.16)",
        },
      },
      borderRadius: {
        card: "12px",
      },
    },
  },
  plugins: [],
};
