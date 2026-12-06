export interface TextLocation {
  readonly line: number;
  readonly column: number;
}

export function buildLineStarts(text: string): number[] {
  const starts = [0];
  for (let index = 0; index < text.length; index += 1) {
    if (text[index] === "\n") {
      starts.push(index + 1);
    }
  }
  return starts;
}

export function locateOffset(lineStarts: readonly number[], offset: number): TextLocation {
  let low = 0;
  let high = lineStarts.length - 1;
  while (low <= high) {
    const middle = (low + high) >>> 1;
    if (lineStarts[middle] <= offset) {
      low = middle + 1;
    } else {
      high = middle - 1;
    }
  }
  const lineIndex = Math.max(0, high);
  return {
    line: lineIndex + 1,
    column: offset - lineStarts[lineIndex] + 1,
  };
}

export function isHighSurrogate(value: number): boolean {
  return value >= 0xd800 && value <= 0xdbff;
}

export function isLowSurrogate(value: number): boolean {
  return value >= 0xdc00 && value <= 0xdfff;
}

export function safeSliceStart(text: string, start: number): number {
  let safe = Math.max(0, Math.min(start, text.length));
  if (safe > 0 && safe < text.length && isLowSurrogate(text.charCodeAt(safe))) {
    safe -= 1;
  }
  return safe;
}

export function safeSliceEnd(text: string, end: number): number {
  let safe = Math.max(0, Math.min(end, text.length));
  if (safe > 0 && safe < text.length && isHighSurrogate(text.charCodeAt(safe - 1))) {
    safe += 1;
  }
  return safe;
}