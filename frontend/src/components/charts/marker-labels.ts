/** Lay out event names above a plot so that none overlap, whatever the width. */

export interface LabelIn {
  text: string;
  /** Centre of the event, px. */
  x: number;
}

export interface PlacedLabel extends LabelIn {
  lane: number;
}

const CHAR_WIDTH = 5.4; // the 10 px sans the charts use, on average
const GAP = 8;

/**
 * Give each label the first lane with room, pushed inside the edges. A label that fits
 * in no lane is left out: its shading and tooltip still show the event.
 */
export function placeLabels(
  labels: LabelIn[],
  { left, right, maxLanes = 2 }: { left: number; right: number; maxLanes?: number },
): { labels: PlacedLabel[]; lanes: number } {
  const laneEnds: number[] = [];
  const placed: PlacedLabel[] = [];
  for (const l of [...labels].sort((a, b) => a.x - b.x)) {
    const half = (l.text.length * CHAR_WIDTH) / 2;
    const x = Math.min(Math.max(l.x, left + half), right - half);
    let lane = laneEnds.findIndex((end) => x - half >= end + GAP);
    if (lane === -1) {
      if (laneEnds.length >= maxLanes) continue;
      lane = laneEnds.length;
    }
    laneEnds[lane] = x + half;
    placed.push({ text: l.text, x, lane });
  }
  return { labels: placed, lanes: laneEnds.length };
}
