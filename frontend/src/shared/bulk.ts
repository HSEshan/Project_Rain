// The most ids one bulk request may carry; the server refuses more with a 422
// (`MAX_BULK_IDS` in backend/rest_api/src/utils/ids.py). Keep the two equal.
export const MAX_BULK_IDS = 200;

/** `items` in consecutive slices of at most `size`. */
export function chunked<T>(items: T[], size: number = MAX_BULK_IDS): T[][] {
  const slices: T[][] = [];
  for (let start = 0; start < items.length; start += size) {
    slices.push(items.slice(start, start + size));
  }
  return slices;
}
