import React from 'react';
import {AbsoluteFill, interpolate, spring, useCurrentFrame} from 'remotion';
import type {SignaturePart} from './types';

// The channel's visual signature on a legends autopilot Reel (docs/AUTOPILOT_IDENTITY.md, I-4):
// a name card in scene 1 and an end card in the last scene, in the quiz card's colours.

const FONT = "'Arial Black', 'Segoe UI Black', Arial, sans-serif";
const BODY_FONT = "'Segoe UI', Arial, sans-serif";
const GOLD = '#ffc83c';
const NAVY = 'rgba(8, 10, 24, 0.82)';

/** Seconds: the name card's longest stay, and the end card's length. */
export const NAME_SECONDS = 4;
export const END_SECONDS = 3;
/** Pixels from the top: where the name card ends, a little above the captions. */
const NAME_BOTTOM = 1120;

const NameCard: React.FC<{part: SignaturePart; fps: number; durationInFrames: number}> = ({
  part,
  fps,
  durationInFrames,
}) => {
  const frame = useCurrentFrame();
  const shown = Math.min(durationInFrames, Math.round(NAME_SECONDS * fps));
  const leaveFrames = Math.round(fps / 2);
  if (frame >= shown) return null;
  // There from the first frame (the thumbnail); slides off in its last half second.
  const leave = interpolate(frame, [shown - leaveFrames, shown], [0, 1], {
    extrapolateLeft: 'clamp',
    extrapolateRight: 'clamp',
  });
  const line = [part.year, part.channel?.toUpperCase()].filter(Boolean).join(' · ');
  const name = part.name ?? '';
  return (
    // Its bottom edge stays above the captions (which start at y=1150), so a long name grows upwards.
    <AbsoluteFill style={{justifyContent: 'flex-end', alignItems: 'flex-start', paddingBottom: 1920 - NAME_BOTTOM, paddingLeft: 70}}>
      <div
        style={{
          display: 'flex',
          maxWidth: 820,
          opacity: 1 - leave,
          transform: `translateX(${-120 * leave}px)`,
          boxShadow: '0 18px 60px rgba(0, 0, 0, 0.45)',
        }}
      >
        <div style={{width: 14, flexShrink: 0, backgroundColor: GOLD, borderRadius: '8px 0 0 8px'}} />
        <div style={{minWidth: 0, padding: '20px 32px', backgroundColor: NAVY, borderRadius: '0 18px 18px 0'}}>
          <div
            style={{
              fontFamily: FONT,
              fontSize: name.length > 30 ? 44 : name.length > 18 ? 52 : 66,
              lineHeight: 1.08,
              color: 'white',
              overflowWrap: 'anywhere',
            }}
          >
            {name}
          </div>
          {line ? (
            <div style={{fontFamily: FONT, fontSize: 34, letterSpacing: 2, color: GOLD, marginTop: 10, overflowWrap: 'anywhere'}}>
              {line}
            </div>
          ) : null}
        </div>
      </div>
    </AbsoluteFill>
  );
};

const EndCard: React.FC<{part: SignaturePart; fps: number; from: number}> = ({part, fps, from}) => {
  const frame = useCurrentFrame();
  const enter = spring({frame: frame - from, fps, config: {damping: 15, stiffness: 150}});
  return (
    <AbsoluteFill style={{justifyContent: 'flex-start', alignItems: 'center', paddingTop: 300}}>
      <div
        style={{
          width: 860,
          padding: '40px 44px',
          borderRadius: 36,
          backgroundColor: NAVY,
          border: '3px solid rgba(255, 255, 255, 0.16)',
          boxShadow: '0 24px 80px rgba(0, 0, 0, 0.5)',
          textAlign: 'center',
          color: 'white',
          opacity: enter,
          transform: `scale(${interpolate(enter, [0, 1], [0.85, 1])})`,
        }}
      >
        {part.channel ? (
          <div style={{fontFamily: FONT, fontSize: 60, lineHeight: 1.1, color: GOLD, letterSpacing: 2, overflowWrap: 'anywhere'}}>
            {part.channel.toUpperCase()}
          </div>
        ) : null}
        <div style={{fontFamily: BODY_FONT, fontWeight: 700, fontSize: 46, marginTop: part.channel ? 24 : 0}}>
          Follow for a new legend every day
        </div>
      </div>
    </AbsoluteFill>
  );
};

/** The frame of the scene where the end card starts (it takes the on-screen text's place). */
export const endCardFrom = (fps: number, durationInFrames: number): number =>
  Math.max(0, durationInFrames - Math.round(END_SECONDS * fps));

export const Signature: React.FC<{part: SignaturePart; fps: number; durationInFrames: number}> = ({
  part,
  fps,
  durationInFrames,
}) => {
  const frame = useCurrentFrame();
  if (part.kind === 'name') return <NameCard part={part} fps={fps} durationInFrames={durationInFrames} />;
  const from = endCardFrom(fps, durationInFrames);
  if (frame < from) return null;
  return <EndCard part={part} fps={fps} from={from} />;
};
