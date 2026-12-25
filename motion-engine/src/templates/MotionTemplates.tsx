import React from "react";
import { AbsoluteFill, interpolate, spring, useCurrentFrame, useVideoConfig } from "remotion";
import { BaseTemplateProps, THARUNS_TAKE_THEME } from "./theme";

function useTheme(overrides?: BaseTemplateProps["theme"]) {
  return { ...THARUNS_TAKE_THEME, ...(overrides ?? {}) };
}

function useEnterExit(speed = 1) {
  const frame = useCurrentFrame();
  const { fps, durationInFrames } = useVideoConfig();
  const enter = spring({ frame: frame * speed, fps, config: { damping: 18, stiffness: 120 } });
  const exitFrames = Math.min(12, Math.max(4, Math.floor(durationInFrames * 0.2)));
  const exit = interpolate(frame, [durationInFrames - exitFrames, durationInFrames], [1, 0], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });
  return { enter, exit, alpha: Math.min(1, enter * exit) };
}

function posStyle(pos: BaseTemplateProps["position"]): React.CSSProperties {
  if (pos === "top") return { justifyContent: "flex-start", paddingTop: "7%" };
  if (pos === "bottom") return { justifyContent: "flex-end", paddingBottom: "8%" };
  return { justifyContent: "center" };
}

// 1. Animated text emphasis (transparent overlay-ready)
export const AnimatedTextEmphasis: React.FC<BaseTemplateProps> = (props) => {
  const t = useTheme(props.theme);
  const { enter, alpha } = useEnterExit(props.speed ?? 1);
  const y = interpolate(enter, [0, 1], [24, 0]);
  return (
    <AbsoluteFill style={{ alignItems: "center", ...posStyle(props.position ?? "center"), fontFamily: t.fontFamily }}>
      <div
        style={{
          opacity: alpha * (props.opacity ?? 1),
          transform: `translateY(${y}px) scale(${0.92 + enter * 0.08})`,
          background: `${t.primary}E8`,
          border: `3px solid ${t.accent}`,
          borderRadius: 16,
          padding: "20px 36px",
          maxWidth: "84%",
          textAlign: "center",
          boxShadow: "0 14px 40px rgba(0,0,0,0.42)",
        }}
      >
        {props.accentText && (
          <div style={{ color: t.accent, fontSize: 22, fontWeight: 700, letterSpacing: 2, textTransform: "uppercase", marginBottom: 6 }}>
            {props.accentText}
          </div>
        )}
        <div style={{ color: t.textLight, fontSize: 44, fontWeight: 800, lineHeight: 1.15 }}>
          {props.title ?? "Key Takeaway"}
        </div>
        {props.subtitle && (
          <div style={{ color: t.sand, fontSize: 24, marginTop: 8, opacity: 0.92 }}>{props.subtitle}</div>
        )}
      </div>
    </AbsoluteFill>
  );
};

// 2. Lower third
export const LowerThird: React.FC<BaseTemplateProps> = (props) => {
  const t = useTheme(props.theme);
  const { enter, alpha } = useEnterExit(props.speed ?? 1);
  const x = interpolate(enter, [0, 1], [-40, 0]);
  return (
    <AbsoluteFill style={{ justifyContent: "flex-end", alignItems: "flex-start", padding: "0 0 7% 5%", fontFamily: t.fontFamily }}>
      <div style={{ opacity: alpha, transform: `translateX(${x}px)`, display: "flex", alignItems: "stretch", borderRadius: 10, overflow: "hidden", boxShadow: "0 10px 30px rgba(0,0,0,0.4)" }}>
        <div style={{ width: 8, background: t.accent }} />
        <div style={{ background: `${t.primary}F0`, padding: "14px 26px" }}>
          <div style={{ color: t.textLight, fontSize: 30, fontWeight: 700 }}>{props.title ?? "THARUN'S TAKE"}</div>
          {props.subtitle && <div style={{ color: t.sand, fontSize: 20, marginTop: 2 }}>{props.subtitle}</div>}
        </div>
      </div>
    </AbsoluteFill>
  );
};

// 3. Quote reveal
export const QuoteReveal: React.FC<BaseTemplateProps> = (props) => {
  const t = useTheme(props.theme);
  const { enter, alpha } = useEnterExit(props.speed ?? 1);
  return (
    <AbsoluteFill style={{ alignItems: "center", ...posStyle(props.position ?? "center"), fontFamily: t.fontFamily }}>
      <div style={{ opacity: alpha, transform: `scale(${0.95 + enter * 0.05})`, background: `${t.primary}EE`, borderLeft: `8px solid ${t.accent}`, borderRadius: 12, padding: "28px 40px", maxWidth: "82%", boxShadow: "0 14px 36px rgba(0,0,0,0.45)" }}>
        <div style={{ color: t.accent, fontSize: 48, lineHeight: 0.7, fontWeight: 900 }}>"</div>
        <div style={{ color: t.textLight, fontSize: 34, fontStyle: "italic", fontWeight: 600, lineHeight: 1.3 }}>
          {props.title ?? "Don't just stay silent. Say what's in your heart."}
        </div>
        {props.subtitle && <div style={{ color: t.sand, fontSize: 20, marginTop: 12 }}>— {props.subtitle}</div>}
      </div>
    </AbsoluteFill>
  );
};

// 4. Headline / article card
export const HeadlineCard: React.FC<BaseTemplateProps> = (props) => {
  const t = useTheme(props.theme);
  const { enter, alpha } = useEnterExit(props.speed ?? 1);
  const y = interpolate(enter, [0, 1], [-24, 0]);
  return (
    <AbsoluteFill style={{ alignItems: "center", ...posStyle(props.position ?? "top"), fontFamily: t.fontFamily }}>
      <div style={{ opacity: alpha, transform: `translateY(${y}px)`, background: t.light, color: t.textDark, borderRadius: 14, padding: "22px 34px", maxWidth: "86%", borderTop: `6px solid ${t.accent}`, boxShadow: "0 14px 36px rgba(0,0,0,0.35)" }}>
        <div style={{ color: t.accent, fontSize: 18, fontWeight: 800, letterSpacing: 1.6, textTransform: "uppercase" }}>{props.accentText ?? "THARUN'S TAKE"}</div>
        <div style={{ fontSize: 36, fontWeight: 800, lineHeight: 1.2, marginTop: 6 }}>{props.title ?? "Headline Title"}</div>
        {props.subtitle && <div style={{ fontSize: 22, color: "#3d465a", marginTop: 8 }}>{props.subtitle}</div>}
      </div>
    </AbsoluteFill>
  );
};

// 5. Stat emphasis
export const StatEmphasis: React.FC<BaseTemplateProps> = (props) => {
  const t = useTheme(props.theme);
  const { enter, alpha } = useEnterExit(props.speed ?? 1);
  return (
    <AbsoluteFill style={{ alignItems: "center", ...posStyle(props.position ?? "center"), fontFamily: t.fontFamily }}>
      <div style={{ opacity: alpha, transform: `scale(${0.88 + enter * 0.12})`, background: `${t.primary}F0`, borderRadius: 18, padding: "26px 46px", textAlign: "center", border: `2px solid ${t.accent}` }}>
        <div style={{ color: t.accent, fontSize: 72, fontWeight: 900, lineHeight: 1 }}>{props.accentText ?? "100%"}</div>
        <div style={{ color: t.textLight, fontSize: 28, fontWeight: 600, marginTop: 8 }}>{props.title ?? "Statistic Label"}</div>
      </div>
    </AbsoluteFill>
  );
};

// 6. Comparison graphic
export const ComparisonGraphic: React.FC<BaseTemplateProps> = (props) => {
  const t = useTheme(props.theme);
  const { enter, alpha } = useEnterExit(props.speed ?? 1);
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", fontFamily: t.fontFamily }}>
      <div style={{ opacity: alpha, transform: `scale(${0.94 + enter * 0.06})`, display: "flex", gap: 24, maxWidth: "88%" }}>
        <div style={{ background: `${t.primary}EE`, border: `2px solid ${t.sand}`, borderRadius: 14, padding: "24px 32px", color: t.textLight, minWidth: 260 }}>
          <div style={{ fontSize: 18, color: t.sand, textTransform: "uppercase", letterSpacing: 1 }}>Option A</div>
          <div style={{ fontSize: 28, fontWeight: 700, marginTop: 6 }}>{props.title ?? "Stay Silent"}</div>
        </div>
        <div style={{ background: `${t.accent}EE`, borderRadius: 14, padding: "24px 32px", color: "#fff", minWidth: 260 }}>
          <div style={{ fontSize: 18, opacity: 0.9, textTransform: "uppercase", letterSpacing: 1 }}>Option B</div>
          <div style={{ fontSize: 28, fontWeight: 700, marginTop: 6 }}>{props.subtitle ?? "Be Honest"}</div>
        </div>
      </div>
    </AbsoluteFill>
  );
};

// 7. Process / sequence graphic
export const ProcessGraphic: React.FC<BaseTemplateProps> = (props) => {
  const t = useTheme(props.theme);
  const { enter, alpha } = useEnterExit(props.speed ?? 1);
  const steps = (props.title ?? "Step 1|Step 2|Step 3").split("|").slice(0, 4);
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "center", fontFamily: t.fontFamily }}>
      <div style={{ opacity: alpha, display: "flex", gap: 16, alignItems: "center", transform: `translateY(${(1 - enter) * 18}px)` }}>
        {steps.map((st, idx) => (
          <React.Fragment key={idx}>
            <div style={{ background: `${t.primary}F0`, border: `2px solid ${t.accent}`, borderRadius: 12, padding: "18px 26px", color: t.textLight, fontSize: 24, fontWeight: 700 }}>
              {st.trim()}
            </div>
            {idx < steps.length - 1 && <div style={{ color: t.accent, fontSize: 28, fontWeight: 900 }}>→</div>}
          </React.Fragment>
        ))}
      </div>
    </AbsoluteFill>
  );
};

// 8. Animated image pan/zoom card (text fallback card when used standalone)
export const ImagePanZoom: React.FC<BaseTemplateProps> = (props) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const t = useTheme(props.theme);
  const scale = interpolate(frame, [0, durationInFrames], [1, 1.08], { extrapolateRight: "clamp" });
  return (
    <AbsoluteFill style={{ background: t.primary, alignItems: "center", justifyContent: "center", fontFamily: t.fontFamily }}>
      <div style={{ transform: `scale(${scale})`, border: `4px solid ${t.accent}`, borderRadius: 18, padding: "40px 56px", background: `${t.sand}`, color: t.textDark, textAlign: "center" }}>
        <div style={{ fontSize: 34, fontWeight: 800 }}>{props.title ?? "Contextual Visual"}</div>
        {props.subtitle && <div style={{ fontSize: 22, marginTop: 8 }}>{props.subtitle}</div>}
      </div>
    </AbsoluteFill>
  );
};

// 9. Split-screen header card
export const SplitScreenCard: React.FC<BaseTemplateProps> = (props) => <ComparisonGraphic {...props} />;

// 10. Meme / reaction reveal badge
export const MemeReactionReveal: React.FC<BaseTemplateProps> = (props) => {
  const t = useTheme(props.theme);
  const { enter, alpha } = useEnterExit(props.speed ?? 1.4);
  return (
    <AbsoluteFill style={{ alignItems: "center", justifyContent: "flex-start", paddingTop: "6%", fontFamily: t.fontFamily }}>
      <div style={{ opacity: alpha, transform: `scale(${0.7 + enter * 0.3}) rotate(${(1 - enter) * -6}deg)`, background: t.accent, color: "#fff", borderRadius: 99, padding: "14px 32px", fontSize: 32, fontWeight: 900, boxShadow: "0 10px 28px rgba(0,0,0,0.4)" }}>
        {props.title ?? "REALITY CHECK"}
      </div>
    </AbsoluteFill>
  );
};

// 11. Subtle cinematic punch hint (frame border accent)
export const CinematicPunchHint: React.FC<BaseTemplateProps> = (props) => {
  const t = useTheme(props.theme);
  const { alpha } = useEnterExit(props.speed ?? 1);
  return (
    <AbsoluteFill style={{ pointerEvents: "none", fontFamily: t.fontFamily }}>
      <div style={{ position: "absolute", inset: "4%", border: `3px solid ${t.accent}`, borderRadius: 12, opacity: alpha * 0.55 }} />
    </AbsoluteFill>
  );
};

// 12. Contextual transition wipe
export const ContextualTransitionWipe: React.FC<BaseTemplateProps> = (props) => {
  const frame = useCurrentFrame();
  const { durationInFrames } = useVideoConfig();
  const t = useTheme(props.theme);
  const progress = interpolate(frame, [0, durationInFrames], [-110, 110]);
  return (
    <AbsoluteFill style={{ overflow: "hidden" }}>
      <div style={{ position: "absolute", top: 0, bottom: 0, width: "110%", left: `${progress}%`, background: `linear-gradient(90deg, transparent, ${t.accent}, ${t.primary}, transparent)` }} />
    </AbsoluteFill>
  );
};
