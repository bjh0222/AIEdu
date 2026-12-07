function tokenize(value: string): string[] {
  return value.normalize("NFC").match(/\d+|\D+/gu) ?? [];
}

function compareNumbers(left: string, right: string): number {
  const normalizedLeft = left.replace(/^0+(?=\d)/, "");
  const normalizedRight = right.replace(/^0+(?=\d)/, "");

  if (normalizedLeft.length !== normalizedRight.length) {
    return normalizedLeft.length < normalizedRight.length ? -1 : 1;
  }
  if (normalizedLeft === normalizedRight) {
    if (left.length !== right.length) {
      return left.length < right.length ? -1 : 1;
    }
    return 0;
  }
  return normalizedLeft < normalizedRight ? -1 : 1;
}

function compareText(left: string, right: string): number {
  const foldedLeft = left.toLowerCase();
  const foldedRight = right.toLowerCase();
  if (foldedLeft === foldedRight) {
    return 0;
  }
  return foldedLeft < foldedRight ? -1 : 1;
}

/**
 * Locale-independent natural ordering. Numeric runs are compared by value and non-numeric runs
 * are compared case-insensitively with a stable case-sensitive tie break.
 */
export function naturalCompare(left: string, right: string): number {
  const normalizedLeft = left.normalize("NFC");
  const normalizedRight = right.normalize("NFC");
  const leftTokens = tokenize(normalizedLeft);
  const rightTokens = tokenize(normalizedRight);
  const sharedLength = Math.min(leftTokens.length, rightTokens.length);

  for (let index = 0; index < sharedLength; index += 1) {
    const leftToken = leftTokens[index];
    const rightToken = rightTokens[index];
    const leftNumeric = /^\d+$/u.test(leftToken);
    const rightNumeric = /^\d+$/u.test(rightToken);

    let result: number;
    if (leftNumeric && rightNumeric) {
      result = compareNumbers(leftToken, rightToken);
    } else if (leftNumeric !== rightNumeric) {
      result = leftNumeric ? -1 : 1;
    } else {
      result = compareText(leftToken, rightToken);
    }

    if (result !== 0) {
      return result;
    }
  }

  if (leftTokens.length !== rightTokens.length) {
    return leftTokens.length < rightTokens.length ? -1 : 1;
  }
  if (normalizedLeft === normalizedRight) {
    return 0;
  }
  return normalizedLeft < normalizedRight ? -1 : 1;
}

export function naturalSort<T>(items: readonly T[], key: (item: T) => string): T[] {
  return [...items].sort((left, right) => naturalCompare(key(left), key(right)));
}