import React from "react";
import {
  AbsoluteFill,
  interpolate,
  spring,
  useCurrentFrame,
  useVideoConfig,
} from "remotion";

const COLORS = {
  navyDeep: "#091021",
  navyMid: "#111D38",
  cream: "#F5EFE6",
  creamMuted: "rgba(245, 239, 230, 0.72)",
  coral: "#FF6B57",
  coralSoft: "rgba(255, 107, 87, 0.16)",
  border: "rgba(245, 239, 230, 0.14)",
};

const CAPTION_WORDS: Array<{ text: string; startSec: number; endSec: number; keyword?: boolean }> = [
  { text: "Local", startSec: 1.0, endSec: 1.45 },
  { text: "motion", startSec: 1.45, endSec: 1.9, keyword: true },
  { text: "rendering", startSec: 1.9, endSec: 2.45 },
  { text: "verified", startSec: 2.45, endSec: 3.05, keyword: true },
  { text: "at", startSec: 3.05, endSec: 3.3 },
  { text: "1080p", startSec: 3.3, endSec: 3.85, keyword: true },
  { text: "30fps.", startSec: 3.85, endSec: 5.0 },
];

export const StudioTest: React.FC = () => {
  const frame = useCurrentFrame();
  const { fps } = useVideoConfig();
  const timeSec = frame / fps;

  const badgeProgress = spring({
    frame,
    fps,
    config: { damping: 18, stiffness: 120 },
  });

  const titleProgress = spring({
    frame: frame - 8,
    fps,
    config: { damping: 16, stiffness: 105 },
  });

  const takeProgress = spring({
    frame: frame - 18,
    fps,
    config: { damping: 14, stiffness: 115 },
  });

  const underlineProgress = spring({
    frame: frame - 26,
    fps,
    config: { damping: 20, stiffness: 90 },
  });

  const captionEntrance = spring({
    frame: frame - 28,
    fps,
    config: { damping: 18, stiffness: 100 },
  });

  const outroOpacity = interpolate(frame, [132, 149], [1, 0.82], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const bgShift = interpolate(frame, [0, 150], [0, 48], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  const titleTranslateY = interpolate(titleProgress, [0, 1], [48, 0]);
  const takeTranslateY = interpolate(takeProgress, [0, 1], [56, 0]);
  const badgeTranslateY = interpolate(badgeProgress, [0, 1], [-18, 0]);
  const captionTranslateY = interpolate(captionEntrance, [0, 1], [28, 0]);
  const progressWidth = interpolate(frame, [0, 149], [0, 100], {
    extrapolateLeft: "clamp",
    extrapolateRight: "clamp",
  });

  return (
    <AbsoluteFill
      style={{
        backgroundColor: COLORS.navyDeep,
        backgroundImage: `radial-gradient(circle at ${50 + bgShift * 0.15}% 40%, ${COLORS.navyMid} 0%, ${COLORS.navyDeep} 68%)`,
        color: COLORS.cream,
        fontFamily: '"Segoe UI", "Helvetica Neue", Arial, sans-serif',
        justifyContent: "center",
        alignItems: "center",
        opacity: outroOpacity,
        overflow: "hidden",
      }}
    >
      {/* Subtle architectural accent lines */}
      <div
        style={{
          position: "absolute",
          inset: 64,
          border: `1px solid ${COLORS.border}`,
          borderRadius: 24,
          pointerEvents: "none",
        }}
      />
      <div
        style={{
          position: "absolute",
          top: -160,
          right: -120,
          width: 520,
          height: 520,
          borderRadius: "50%",
          background: COLORS.coralSoft,
          filter: "blur(90px)",
          transform: `translateX(${-bgShift}px)`,
        }}
      />

      {/* Eyebrow badge */}
      <div
        style={{
          opacity: badgeProgress,
          transform: `translateY(${badgeTranslateY}px)`,
          display: "flex",
          alignItems: "center",
          gap: 12,
          padding: "10px 24px",
          borderRadius: 999,
          border: `1px solid ${COLORS.coral}`,
          backgroundColor: COLORS.coralSoft,
          fontSize: 22,
          fontWeight: 700,
          letterSpacing: "0.22em",
          textTransform: "uppercase",
          marginBottom: 42,
        }}
      >
        <span
          style={{
            width: 10,
            height: 10,
            borderRadius: "50%",
            backgroundColor: COLORS.coral,
          }}
        />
        <span style={{ color: COLORS.cream }}>Studio</span>
        <span style={{ color: COLORS.coral }}>Test</span>
      </div>

      {/* Main Title */}
      <div
        style={{
          display: "flex",
          alignItems: "baseline",
          gap: 28,
          fontSize: 124,
          fontWeight: 800,
          letterSpacing: "-0.03em",
          lineHeight: 1.05,
        }}
      >
        <span
          style={{
            color: COLORS.cream,
            opacity: titleProgress,
            transform: `translateY(${titleTranslateY}px)`,
            display: "inline-block",
          }}
        >
          THARUN&apos;S
        </span>
        <span
          style={{
            color: COLORS.coral,
            opacity: takeProgress,
            transform: `translateY(${takeTranslateY}px)`,
            display: "inline-block",
          }}
        >
          TAKE
        </span>
      </div>

      {/* Coral animated underline */}
      <div
        style={{
          marginTop: 26,
          width: 460 * underlineProgress,
          height: 8,
          borderRadius: 999,
          backgroundColor: COLORS.coral,
        }}
      />

      {/* Animated Caption */}
      <div
        style={{
          position: "absolute",
          bottom: 132,
          opacity: captionEntrance,
          transform: `translateY(${captionTranslateY}px)`,
          display: "flex",
          alignItems: "center",
          gap: 16,
          padding: "18px 36px",
          borderRadius: 18,
          backgroundColor: "rgba(9, 16, 33, 0.82)",
          border: `1px solid ${COLORS.border}`,
          fontSize: 38,
          fontWeight: 600,
        }}
      >
        {CAPTION_WORDS.map((word) => {
          const isActive = timeSec >= word.startSec && timeSec < word.endSec;
          const isPassed = timeSec >= word.endSec;
          const highlightColor = isActive
            ? COLORS.coral
            : isPassed && word.keyword
              ? COLORS.coral
              : isPassed
                ? COLORS.cream
                : COLORS.creamMuted;
          const wordStartFrame = Math.round(word.startSec * fps);
          const wordEndFrame = Math.round(word.endSec * fps);
          const wordDur = wordEndFrame - wordStartFrame;
          const ramp = Math.min(5, Math.max(1, Math.floor((wordDur - 1) / 2)));
          const activeProgress =
            frame >= wordStartFrame && frame < wordEndFrame && wordDur >= 3
              ? interpolate(
                  frame,
                  [wordStartFrame, wordStartFrame + ramp, wordEndFrame - ramp, wordEndFrame],
                  [1, 1.09, 1.09, 1],
                  { extrapolateLeft: "clamp", extrapolateRight: "clamp" },
                )
              : isActive
                ? 1.06
                : 1;

          return (
            <span
              key={word.text}
              style={{
                color: highlightColor,
                transform: `scale(${activeProgress})`,
                display: "inline-block",
                borderBottom: isActive ? `3px solid ${COLORS.coral}` : "3px solid transparent",
                paddingBottom: 2,
              }}
            >
              {word.text}
            </span>
          );
        })}
      </div>

      {/* Timeline Progress Bar */}
      <div
        style={{
          position: "absolute",
          bottom: 64,
          left: 64,
          right: 64,
          height: 4,
          borderRadius: 999,
          backgroundColor: "rgba(245, 239, 230, 0.12)",
          overflow: "hidden",
        }}
      >
        <div
          style={{
            width: `${progressWidth}%`,
            height: "100%",
            backgroundColor: COLORS.coral,
          }}
        />
      </div>
    </AbsoluteFill>
  );
};
