import type { useLanguage } from '../i18n'
import type { Command, Summary } from './api'

type Pick = ReturnType<typeof useLanguage>['pick']
export type Pair = [string, string]

export const statuses: Record<Summary['status'], Pair> = {
  SUBMITTED: ['Поступила', 'Gowuşdy'],
  TRIAGE: ['Первичная оценка', 'Ilkinji baha'],
  AWAITING_PARTIES: ['Ожидаются объяснения', 'Düşündirişlere garaşylýar'],
  IN_REVIEW: ['На рассмотрении', 'Seredilýär'],
  RESOLUTION_PROPOSED: ['Предложено урегулирование', 'Çözgüt teklip edildi'],
  RESOLVED: ['Урегулирована', 'Çözüldi'],
  REJECTED: ['Отклонена', 'Ret edildi'],
  APPEALED: ['Обжалована', 'Şikaýat edildi'],
}
export const targets: Record<Summary['target_type'], Pair> = {
  ORDER: ['Заказ или запись', 'Sargyt ýa-da ýazylma'],
  CATEGORY: ['Категория', 'Kategoriýa'],
  ACCOUNT: ['Аккаунт', 'Hasap'],
  VACANCY: ['Вакансия', 'Iş orny'],
  JOB_APPLICATION: ['Отклик на вакансию', 'Iş ornuna ýüzlenme'],
}
export const priorities: Record<Summary['priority'], Pair> = {
  SAFETY: ['Безопасность', 'Howpsuzlyk'],
  STANDARD: ['Стандартный', 'Adaty'],
}
export const reasons: Record<Summary['reason'], Pair> = {
  GENERAL: ['Обычное обращение', 'Adaty ýüzlenme'],
  SERVICE_QUALITY: ['Качество услуги', 'Hyzmat hili'],
  HARASSMENT: ['Домогательство', 'Azar bermek'],
  SAFETY_THREAT: ['Угроза безопасности', 'Howpsuzlyk howpy'],
  FRAUD: ['Подозрение на мошенничество', 'Kezzaplyk şübhesi'],
  JOB_PLACEMENT_FEE: ['Плата за трудоустройство', 'Işe ýerleşmek tölegi'],
  DISCRIMINATION: ['Дискриминация', 'Kemsitme'],
  SPAM: ['Спам', 'Spam'],
  FAKE_COMPANY: ['Подозрение на фиктивную компанию', 'Galp kompaniýa şübhesi'],
}
export const commands: Record<Command, Pair> = {
  ASSIGN: ['Назначить ответственного', 'Jogapkär bellemek'],
  REASSIGN: ['Передать дело', 'Işi geçirmek'],
  REQUEST_STATEMENTS: ['Запросить объяснения', 'Düşündiriş soramak'],
  START_REVIEW: ['Начать рассмотрение', 'Seretmäge başlamak'],
  PROPOSE_RESOLUTION: ['Предложить урегулирование', 'Çözgüt teklip etmek'],
  RESOLVE: ['Урегулировать', 'Çözmek'],
  REJECT: ['Отклонить обращение', 'Ýüzlenmäni ret etmek'],
  ASSIGN_APPEAL: ['Принять апелляцию к пересмотру', 'Şikaýata täzeden seretmek'],
}
export const accessPurposes = {
  'Assigned complaint review': ['Рассмотрение назначенного обращения', 'Bellenen ýüzlenmä seretmek'],
  'Review pending complaint appeal': ['Рассмотрение апелляции по обращению', 'Ýüzlenme boýunça şikaýata seretmek'],
  'Verify evidence for assigned complaint': ['Проверка доказательств по назначенному обращению', 'Bellenen ýüzlenmäniň subutnamalaryny barlamak'],
  'Assess legal hold for assigned complaint evidence': ['Проверка правового удержания доказательства', 'Subutnamanyň hukuk taýdan saklanmagyny barlamak'],
} satisfies Record<string, Pair>

export function label(pick: Pick, labels: Readonly<Record<string, Pair>>, value: string | null | undefined) {
  if (!value) return '—'
  return Object.hasOwn(labels, value) ? pick(...labels[value]!) : value
}
