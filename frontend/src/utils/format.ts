export function formatDate(value: string | null | undefined, language: string): string {
  if (!value) {
    return "—";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  const locale = language === "ar" ? "ar" : "fr-FR";
  return new Intl.DateTimeFormat(locale, {
    dateStyle: "medium",
    timeStyle: "short",
  }).format(date);
}

export function formatBytes(size: number): string {
  if (size < 1024) {
    return `${size} o`;
  }
  if (size < 1024 * 1024) {
    return `${(size / 1024).toFixed(1)} Ko`;
  }
  return `${(size / (1024 * 1024)).toFixed(1)} Mo`;
}
