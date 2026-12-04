import React from 'react';
import {AbsoluteFill, interpolate, spring, useCurrentFrame} from 'remotion';
import type {QuizPart} from './types';

// The quiz autopilot's card (docs/AUTOPILOT_QUIZ.md), drawn over the scene's background.

const FONT = "'Arial Black', 'Segoe UI Black', Arial, sans-serif";
const BODY_FONT = "'Segoe UI', Arial, sans-serif";
const LETTERS = ['A', 'B', 'C'];
const GOLD = '#ffc83c';
const RIGHT = '#2ecc71';

const panel: React.CSSProperties = {
  width: 940,
  padding: '44px 46px',
  borderRadius: 36,
  backgroundColor: 'rgba(8, 10, 24, 0.82)',
  border: '3px solid rgba(255, 255, 255, 0.16)',
  color: 'white',
  boxShadow: '0 24px 80px rgba(0, 0, 0, 0.5)',
};

const Title: React.FC<{text: string; size?: number}> = ({text, size = 46}) => (
  <div style={{fontFamily: FONT, fontSize: size, color: GOLD, letterSpacing: 2, textAlign: 'center', lineHeight: 1.1}}>
    {text}
  </div>
);

const useEnter = (fps: number) => {
  const frame = useCurrentFrame();
  return spring({frame, fps, config: {damping: 15, stiffness: 150}});
};

const Countdown: React.FC<{part: QuizPart; fps: number; durationInFrames: number}> = ({
  part,
  fps,
  durationInFrames,
}) => {
  const frame = useCurrentFrame();
  const countdownFrames = Math.round((part.countdownSeconds ?? 0) * fps);
  const from = durationInFrames - countdownFrames;
  if (countdownFrames <= 0 || frame < from) return null;
  const left = Math.max(1, Math.ceil((durationInFrames - frame) / fps));
  const withinSecond = ((frame - from) % fps) / fps;
  const pulse = interpolate(withinSecond, [0, 0.25, 1], [1.25, 1, 1]);
  const share = Math.max(0, (durationInFrames - frame) / countdownFrames);
  return (
    <div style={{display: 'flex', flexDirection: 'column', alignItems: 'center', gap: 22, marginTop: 40}}>
      <div
        style={{
          width: 150,
          height: 150,
          borderRadius: '50%',
          background: `conic-gradient(${GOLD} ${share * 360}deg, rgba(255,255,255,0.15) 0deg)`,
          display: 'flex',
          alignItems: 'center',
          justifyContent: 'center',
          transform: `scale(${pulse})`,
        }}
      >
        <div
          style={{
            width: 124,
            height: 124,
            borderRadius: '50%',
            backgroundColor: 'rgba(8, 10, 24, 0.95)',
            display: 'flex',
            alignItems: 'center',
            justifyContent: 'center',
            fontFamily: FONT,
            fontSize: 72,
            color: 'white',
          }}
        >
          {left}
        </div>
      </div>
    </div>
  );
};

const Options: React.FC<{part: QuizPart; reveal: boolean; fps: number}> = ({part, reveal, fps}) => {
  const frame = useCurrentFrame();
  return (
    <div style={{display: 'flex', flexDirection: 'column', gap: 22, marginTop: 38}}>
      {(part.options ?? []).map((option, i) => {
        const enter = spring({frame: frame - 6 - i * 5, fps, config: {damping: 16, stiffness: 170}});
        const right = reveal && i === part.answer;
        const dim = reveal && !right;
        return (
          <div
            key={i}
            style={{
              display: 'flex',
              alignItems: 'center',
              gap: 26,
              padding: '20px 26px',
              borderRadius: 24,
              backgroundColor: right ? RIGHT : 'rgba(255, 255, 255, 0.1)',
              border: `3px solid ${right ? RIGHT : 'rgba(255, 255, 255, 0.22)'}`,
              opacity: enter * (dim ? 0.4 : 1),
              transform: `translateX(${interpolate(enter, [0, 1], [60, 0])}px) scale(${right ? interpolate(spring({frame, fps}), [0, 1], [1, 1.04]) : 1})`,
            }}
          >
            <div
              style={{
                width: 76,
                height: 76,
                flexShrink: 0,
                borderRadius: 18,
                backgroundColor: right ? 'white' : GOLD,
                color: right ? RIGHT : '#141420',
                fontFamily: FONT,
                fontSize: 44,
                display: 'flex',
                alignItems: 'center',
                justifyContent: 'center',
              }}
            >
              {right ? '✓' : LETTERS[i]}
            </div>
            <div style={{fontFamily: BODY_FONT, fontWeight: 700, fontSize: 48, lineHeight: 1.15}}>{option}</div>
          </div>
        );
      })}
    </div>
  );
};

export const QuizCard: React.FC<{part: QuizPart; fps: number; durationInFrames: number}> = ({
  part,
  fps,
  durationInFrames,
}) => {
  const enter = useEnter(fps);
  const style: React.CSSProperties = {
    ...panel,
    // The intro is the Short's first frame (and often its thumbnail): it is there from the start.
    opacity: part.kind === 'intro' ? 1 : enter,
    transform: `scale(${interpolate(enter, [0, 1], [part.kind === 'intro' ? 0.96 : 0.85, 1])})`,
  };

  if (part.kind === 'intro' || part.kind === 'outro') {
    const intro = part.kind === 'intro';
    return (
      <AbsoluteFill style={{justifyContent: 'center', alignItems: 'center'}}>
        <div style={{...style, textAlign: 'center'}}>
          <Title text={part.title} size={intro ? 78 : 56} />
          <div style={{fontFamily: BODY_FONT, fontWeight: 700, fontSize: 50, marginTop: 34, lineHeight: 1.25}}>
            {intro
              ? `${part.total} questions · ${part.secondsEach ?? 5} seconds each`
              : 'How many did you get right?'}
          </div>
          <div style={{fontFamily: BODY_FONT, fontSize: 40, marginTop: 22, opacity: 0.8}}>
            {intro ? 'Answer before the clock runs out!' : 'Comment your score and follow for the next quiz'}
          </div>
        </div>
      </AbsoluteFill>
    );
  }

  const reveal = part.kind === 'answer';
  return (
    <AbsoluteFill style={{justifyContent: 'center', alignItems: 'center'}}>
      <div style={style}>
        <Title text={part.title} size={34} />
        <div
          style={{
            fontFamily: FONT,
            fontSize: 30,
            letterSpacing: 3,
            textAlign: 'center',
            marginTop: 14,
            opacity: 0.75,
          }}
        >
          {reveal ? 'ANSWER' : 'QUESTION'} {part.number}/{part.total}
        </div>
        <div
          style={{
            fontFamily: BODY_FONT,
            fontWeight: 800,
            fontSize: 56,
            lineHeight: 1.2,
            marginTop: 26,
            textAlign: 'center',
          }}
        >
          {part.question}
        </div>
        <Options part={part} reveal={reveal} fps={fps} />
        {reveal && part.fact ? (
          <div
            style={{
              fontFamily: BODY_FONT,
              fontSize: 40,
              lineHeight: 1.3,
              marginTop: 34,
              textAlign: 'center',
              opacity: 0.9,
            }}
          >
            {part.fact}
          </div>
        ) : null}
        <Countdown part={part} fps={fps} durationInFrames={durationInFrames} />
      </div>
    </AbsoluteFill>
  );
};
