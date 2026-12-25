import { Composition } from "remotion";
import { MyComposition } from "./Composition";
import { StudioTest } from "./StudioTest";
import {
  AnimatedTextEmphasis,
  CinematicPunchHint,
  ComparisonGraphic,
  ContextualTransitionWipe,
  HeadlineCard,
  ImagePanZoom,
  LowerThird,
  MemeReactionReveal,
  ProcessGraphic,
  QuoteReveal,
  SplitScreenCard,
  StatEmphasis,
} from "./templates/MotionTemplates";

const COMMON_PROPS = {
  title: "THARUN'S TAKE",
  subtitle: "Original Narrative Motion Template",
  accentText: "KEY POINT",
};

export const RemotionRoot: React.FC = () => {
  return (
    <>
      <MyComposition />
      <Composition id="StudioTest" component={StudioTest} durationInFrames={150} fps={30} width={1920} height={1080} />

      {/* Phase 5 Reusable Parameterized Templates */}
      <Composition id="AnimatedTextEmphasis" component={AnimatedTextEmphasis} durationInFrames={90} fps={30} width={854} height={480} defaultProps={COMMON_PROPS} />
      <Composition id="LowerThird" component={LowerThird} durationInFrames={90} fps={30} width={854} height={480} defaultProps={COMMON_PROPS} />
      <Composition id="QuoteReveal" component={QuoteReveal} durationInFrames={105} fps={30} width={854} height={480} defaultProps={COMMON_PROPS} />
      <Composition id="HeadlineCard" component={HeadlineCard} durationInFrames={90} fps={30} width={854} height={480} defaultProps={COMMON_PROPS} />
      <Composition id="StatEmphasis" component={StatEmphasis} durationInFrames={90} fps={30} width={854} height={480} defaultProps={{ ...COMMON_PROPS, accentText: "100%" }} />
      <Composition id="ComparisonGraphic" component={ComparisonGraphic} durationInFrames={105} fps={30} width={854} height={480} defaultProps={{ title: "Stay Silent", subtitle: "Be Honest" }} />
      <Composition id="ProcessGraphic" component={ProcessGraphic} durationInFrames={105} fps={30} width={854} height={480} defaultProps={{ title: "Pause|Reflect|Speak" }} />
      <Composition id="ImagePanZoom" component={ImagePanZoom} durationInFrames={105} fps={30} width={854} height={480} defaultProps={COMMON_PROPS} />
      <Composition id="SplitScreenCard" component={SplitScreenCard} durationInFrames={105} fps={30} width={854} height={480} defaultProps={{ title: "Expectation", subtitle: "Reality" }} />
      <Composition id="MemeReactionReveal" component={MemeReactionReveal} durationInFrames={60} fps={30} width={854} height={480} defaultProps={{ title: "REALITY CHECK" }} />
      <Composition id="CinematicPunchHint" component={CinematicPunchHint} durationInFrames={90} fps={30} width={854} height={480} defaultProps={COMMON_PROPS} />
      <Composition id="ContextualTransitionWipe" component={ContextualTransitionWipe} durationInFrames={30} fps={30} width={854} height={480} defaultProps={COMMON_PROPS} />
    </>
  );
};
