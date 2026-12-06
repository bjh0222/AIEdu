import { sha256Text } from "./sha256";

function shortHash(value: string, bytes = 12): string {
  return sha256Text(value).slice(0, bytes * 2);
}

export function deterministicBookId(identity: string): string {
  return `book_${shortHash(`aiedu.reader.book-id.v1\0${identity.normalize("NFC")}`)}`;
}

export function deterministicUnitId(bookId: string, relativePath: string): string {
  return `unit_${shortHash(`aiedu.reader.unit-id.v1\0${bookId}\0${relativePath.normalize("NFC")}`)}`;
}

export function deterministicChapterId(unitId: string, order: number, anchor: string | null): string {
  return `chapter_${shortHash(`aiedu.reader.chapter-id.v1\0${unitId}\0${order}\0${anchor ?? ""}`)}`;
}