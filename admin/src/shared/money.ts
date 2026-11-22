export function preciseMinorAmount(amount: string, locale: string) {
  return /^\d+$/.test(amount) ? new Intl.NumberFormat(locale, { maximumFractionDigits: 0 }).format(BigInt(amount)) : '—'
}
