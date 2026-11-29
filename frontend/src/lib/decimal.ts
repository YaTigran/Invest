// Helpers for decimal input. We never convert money to float before
// sending it to the API: the input string is normalised and sent as is.

/** "1 000,50" -> "1000.50". Returns null if the text is not a valid positive decimal. */
export function normalizeAmount(input: string): string | null {
  const s = input.replace(/[\s  ]/g, '').replace(',', '.');
  if (!/^\d+(\.\d+)?$/.test(s)) return null;
  if (!/[1-9]/.test(s)) return null; // zero is not a valid amount
  // Remove leading zeros but keep one before the point.
  return s.replace(/^0+(?=\d)/, '');
}

/** Filter keystrokes: digits, one separator, spaces. */
export function sanitizeAmountInput(input: string): string {
  let s = input.replace(/[^\d.,\s]/g, '').replace('.', ',');
  const i = s.indexOf(',');
  if (i !== -1) s = s.slice(0, i + 1) + s.slice(i + 1).replace(/[.,]/g, '');
  return s;
}
