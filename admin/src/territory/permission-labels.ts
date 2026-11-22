import type { Permission } from './api'

export const permissionLabels: Partial<Record<Permission, readonly [string, string]>> = {
  'admin.operations.read': ['Смотреть состояние системы', 'Ulgamyň ýagdaýyny görmek'],
  'admin.audit.read': ['Читать журнал аудита', 'Audit žurnalyny okamak'],
  'admin.audit.export': ['Выгружать журнал аудита', 'Audit žurnalyny göçürip almak'],
  'admin.users.read': ['Смотреть реестр пользователей', 'Ulanyjylaryň sanawyny görmek'],
  'admin.executors.read': ['Смотреть реестр исполнителей', 'Ýerine ýetirijileriň sanawyny görmek'],
  'executor.verify.review': ['Проверять допуск к категории', 'Kategoriýa rugsadyny barlamak'],
  'executor.verify.documents.read': ['Читать документы о квалификации', 'Hünär resminamalaryny okamak'],
  'executor.identity.review': ['Рассматривать проверку личности', 'Şahsyýet barlagyna seretmek'],
  'executor.identity.documents.read': ['Читать документы о личности', 'Şahsyýet resminamalaryny okamak'],
  'orders.admin.read': ['Смотреть заказы', 'Sargytlary görmek'],
  'orders.admin.escalate': ['Передавать заказ на разбор', 'Sargydy seljerişe geçirmek'],
  'orders.admin.contacts.read': ['Читать контакты по заказу', 'Sargyt boýunça habarlaşyk maglumatlaryny okamak'],
  'orders.admin.tracking.read': ['Читать данные о ходе поездки', 'Saparyň gidişi baradaky maglumatlary okamak'],
  'appointments.admin.read': ['Смотреть записи и расписание', 'Ýazgylary we tertibi görmek'],
  'appointments.admin.cancel': ['Отменять запись', 'Ýazgyny ýatyrmak'],
  'appointments.admin.reschedule': ['Переносить запись', 'Ýazgyny geçirmek'],
  'jobs.vacancies.intervene': ['Приостанавливать и закрывать вакансии', 'Iş orunlaryny wagtlaýyn duruzmak we ýapmak'],
  'jobs.applications.resume.read': ['Читать резюме по отклику', 'Arza boýunça terjimehaly okamak'],
  'complaints.statements.read': ['Читать объяснения по обращению', 'Ýüzlenme boýunça düşündirişleri okamak'],
  'insurance.records.read': ['Читать страховые записи', 'Ätiýaçlandyryş ýazgylaryny okamak'],
}
