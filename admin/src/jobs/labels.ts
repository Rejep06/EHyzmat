import type { Locale } from '../i18n'
import type { Vacancy } from './jobs-queries'

type PickLabel = (ru: string, tk: string) => string

const labels: Record<string, [string, string]> = {
  DRAFT: ['Черновик', 'Garalama'],
  PENDING_REVIEW: ['Ожидает проверки', 'Barlaga garaşýar'],
  NEEDS_INFORMATION: ['Требуется уточнение', 'Goşmaça maglumat gerek'],
  VERIFIED: ['Проверен', 'Barlandy'],
  REJECTED: ['Отклонено', 'Ret edildi'],
  SUSPENDED: ['Приостановлен', 'Wagtlaýyn togtadyldy'],
  PUBLISHED: ['Опубликована', 'Çap edildi'],
  PAUSED: ['Приостановлена', 'Wagtlaýyn togtadyldy'],
  CLOSED: ['Закрыта', 'Ýapyldy'],
  EXPIRED: ['Срок истёк', 'Möhleti gutardy'],
  PENDING: ['Ожидает', 'Garaşýar'],
  APPROVED: ['Одобрено', 'Tassyklandy'],
  SUPERSEDED: ['Есть новая редакция', 'Täze wersiýa bar'],
  OPEN: ['Открыта', 'Açyk'],
  UPHELD: ['Жалоба удовлетворена', 'Şikaýat kanagatlandyryldy'],
  DISMISSED: ['Жалоба отклонена', 'Şikaýat ret edildi'],
  FRAUD: ['Мошенничество', 'Aldawçylyk'],
  PAYMENT_DEMAND: ['Требование оплаты', 'Töleg talaby'],
  DISCRIMINATION: ['Дискриминация', 'Kemsitme'],
  SPAM: ['Спам', 'Spam'],
  FAKE_COMPANY: ['Фиктивная компания', 'Galp kompaniýa'],
  OTHER: ['Другое', 'Başga'],
  INDIVIDUAL: ['Частное лицо', 'Şahsy tarap'],
  ORGANIZATION: ['Организация', 'Gurama'],
  ONSITE: ['На месте', 'Iş ýerinde'],
  HYBRID: ['Гибридный', 'Garyşyk'],
  REMOTE: ['Удалённо', 'Uzakdan'],
  FULL_TIME: ['Полная занятость', 'Doly iş güni'],
  PART_TIME: ['Частичная занятость', 'Doly däl iş güni'],
  TEMPORARY: ['Временная работа', 'Wagtlaýyn iş'],
  SHIFT: ['Сменная работа', 'Çalşykly iş'],
  PROJECT: ['Проектная работа', 'Taslama işi'],
  VERIFY: ['Подтвердить проверку', 'Barlagy tassyklamak'],
  PUBLISH: ['Одобрить и опубликовать', 'Tassyklamak we çap etmek'],
  REJECT: ['Отклонить', 'Ret etmek'],
  SUSPEND: ['Приостановить', 'Wagtlaýyn togtatmak'],
  PAUSE: ['Приостановить публикацию', 'Bildirişi wagtlaýyn togtatmak'],
  CLOSE: ['Закрыть вакансию', 'Iş ornuny ýapmak'],
  UPHOLD: ['Удовлетворить жалобу', 'Şikaýaty kanagatlandyrmak'],
  DISMISS: ['Отклонить жалобу', 'Şikaýaty ret etmek'],
  HOUR: ['за час', 'sagat üçin'],
  DAY: ['за день', 'gün üçin'],
  WEEK: ['за неделю', 'hepde üçin'],
  MONTH: ['за месяц', 'aý üçin'],
  IN_APP: ['В приложении', 'Programmada'],
}

export function jobLabel(value: string | null, pick: PickLabel) {
  if (!value) return '—'
  return Object.hasOwn(labels, value) ? pick(...labels[value]!) : value
}

export function jobDate(value: string | null | undefined, locale: Locale) {
  if (!value || !Number.isFinite(Date.parse(value))) return '—'
  return new Intl.DateTimeFormat(locale === 'tk' ? 'tk-TM' : 'ru-RU', {
    timeZone: 'Asia/Ashgabat', dateStyle: 'medium', timeStyle: 'short',
  }).format(new Date(value))
}

export function jobSalary(salary: Vacancy['salary'], locale: Locale, pick: PickLabel) {
  if (!salary) return pick('Не указана', 'Görkezilmedi')
  const formatter = new Intl.NumberFormat(locale === 'tk' ? 'tk-TM' : 'ru-RU', {
    minimumFractionDigits: 0, maximumFractionDigits: 2,
  })
  const low = formatter.format(salary.amount_min_minor / 100)
  const high = salary.amount_min_minor === salary.amount_max_minor ? '' : ` – ${formatter.format(salary.amount_max_minor / 100)}`
  const period = salary.pay_period === 'PROJECT' ? pick('за проект', 'taslama üçin') : jobLabel(salary.pay_period, pick)
  return `${low}${high} ${salary.currency} · ${period}`
}
