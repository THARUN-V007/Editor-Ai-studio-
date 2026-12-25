export interface MotionTheme {
  primary: string;
  accent: string;
  light: string;
  sand: string;
  textDark: string;
  textLight: string;
  fontFamily: string;
}

export const THARUNS_TAKE_THEME: MotionTheme = {
  primary: "#16213E", // Midnight navy
  accent: "#FF6F59", // Coral
  light: "#F7EFE2", // Cream
  sand: "#EFE6D6", // Sand
  textDark: "#121826",
  textLight: "#F7EFE2",
  fontFamily: '"Segoe UI", system-ui, -apple-system, sans-serif',
};

export interface BaseTemplateProps {
  title?: string;
  subtitle?: string;
  accentText?: string;
  theme?: Partial<MotionTheme>;
  opacity?: number;
  position?: "top" | "center" | "bottom";
  speed?: number;
}
