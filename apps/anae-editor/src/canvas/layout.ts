import type { CanvasPoint, SoundGraph } from "../../../../packages/anae-api-client/src/index.ts";

export const NODE_WIDTH = 248;
export const PORT_TOP = 60;
export const PORT_GAP = 19;
export const COLUMN_GAP = 84;
export const ROW_GAP = 36;
export const CANVAS_MARGIN = 48;
export const NODE_MIN_HEIGHT = 118;
export const VISUALIZER_HEIGHT = 100;
export const PARAM_ROW_HEIGHT = 46;
export const AUTO_ROW_STRIDE = 286;

export function portTop(index: number): number {
  return PORT_TOP + index * PORT_GAP;
}

export function portCenter(index: number): number {
  return portTop(index) + 6;
}

export function estimateNodeHeight(
  inputCount: number,
  outputCount: number,
  paramCount: number,
  hasVisualizer = false,
): number {
  const portRows = Math.max(inputCount, outputCount, 1);
  const portsEnd = PORT_TOP + portRows * PORT_GAP + 6;
  const vizBlock = hasVisualizer ? VISUALIZER_HEIGHT : 0;
  const paramsBlock = paramCount > 0 ? paramCount * PARAM_ROW_HEIGHT + 12 : 10;
  return Math.max(NODE_MIN_HEIGHT, portsEnd + vizBlock + paramsBlock);
}

export function computeAutoLayout(current: SoundGraph | null): Record<string, CanvasPoint> {
  if (current === null || current.nodes.length === 0) return {};
  const outgoing = new Map<string, string[]>();
  const incoming = new Map<string, number>();
  for (const node of current.nodes) {
    outgoing.set(node.id, []);
    incoming.set(node.id, 0);
  }
  for (const connection of current.connections) {
    const from = connection.from.nodeId;
    const to = connection.to.nodeId;
    if (!outgoing.has(from) || !incoming.has(to)) continue;
    outgoing.get(from)?.push(to);
    incoming.set(to, (incoming.get(to) ?? 0) + 1);
  }

  const depth = new Map<string, number>();
  for (const node of current.nodes) {
    if ((incoming.get(node.id) ?? 0) === 0) depth.set(node.id, 0);
  }

  for (let pass = 0; pass < current.nodes.length; pass += 1) {
    let changed = false;
    for (const node of current.nodes) {
      const nodeDepth = depth.get(node.id);
      if (nodeDepth === undefined) continue;
      for (const target of outgoing.get(node.id) ?? []) {
        const next = nodeDepth + 1;
        if ((depth.get(target) ?? -1) < next) {
          depth.set(target, next);
          changed = true;
        }
      }
    }
    if (!changed) break;
  }

  let fallbackColumn = 0;
  for (const node of current.nodes) {
    if (!depth.has(node.id)) {
      depth.set(node.id, fallbackColumn);
      fallbackColumn += 1;
    }
  }

  const columns = new Map<number, string[]>();
  for (const node of current.nodes) {
    const column = depth.get(node.id) ?? 0;
    const list = columns.get(column);
    if (list === undefined) columns.set(column, [node.id]);
    else list.push(node.id);
  }

  const maxRows = Math.max(...[...columns.values()].map((list) => list.length), 1);
  const positions: Record<string, CanvasPoint> = {};
  const sorted = [...columns.entries()].sort((left, right) => left[0] - right[0]);
  for (const [column, ids] of sorted) {
    ids.forEach((id, row) => {
      const verticalOffset = ((maxRows - ids.length) * (AUTO_ROW_STRIDE + ROW_GAP)) / 2;
      positions[id] = {
        x: CANVAS_MARGIN + column * (NODE_WIDTH + COLUMN_GAP),
        y: CANVAS_MARGIN + verticalOffset + row * (AUTO_ROW_STRIDE + ROW_GAP),
      };
    });
  }
  return positions;
}

export function buildBezierWirePath(x1: number, y1: number, x2: number, y2: number): string {
  const bend = Math.max(52, Math.abs(x2 - x1) / 2);
  return `M ${x1} ${y1} C ${x1 + bend} ${y1}, ${x2 - bend} ${y2}, ${x2} ${y2}`;
}
