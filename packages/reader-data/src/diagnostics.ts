import type { ReaderDataLimits, ReaderDiagnostic } from "./types";

export function appendDiagnostic(
  diagnostics: ReaderDiagnostic[],
  diagnostic: ReaderDiagnostic,
  limits: Pick<ReaderDataLimits, "maxDiagnostics">,
): void {
  if (diagnostics.length < limits.maxDiagnostics) {
    diagnostics.push(diagnostic);
    return;
  }

  const marker: ReaderDiagnostic = {
    code: "diagnostics_truncated",
    severity: "warning",
    message: `Only the first ${limits.maxDiagnostics} diagnostics are retained.`,
    details: { maximum: limits.maxDiagnostics },
  };
  diagnostics[diagnostics.length - 1] = marker;
}

export function hasDiagnosticCode(
  diagnostics: readonly ReaderDiagnostic[],
  code: string,
): boolean {
  return diagnostics.some((diagnostic) => diagnostic.code === code);
}