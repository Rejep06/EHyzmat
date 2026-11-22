import { Link } from 'react-router-dom'
import { useEffectiveAccess } from '../auth/effective-access'
import { useLanguage } from '../i18n'
import { localDate, Panel } from '../shared/operations'
import { useScopeLabels } from '../users/verification-presentation'

const roleNames: Record<string, [string, string]> = {
  SUPER_ADMIN: ['Владелец', 'Eýe'],
  REGIONAL_MANAGER: ['Управляющий регионом', 'Sebit dolandyryjysy'],
  CATEGORY_MANAGER: ['Управляющий категорией', 'Kategoriýa dolandyryjysy'],
  SUPPORT: ['Поддержка', 'Goldaw'],
  MODERATOR: ['Модератор', 'Moderator'],
  FINANCE_VIEWER: ['Просмотр финансов', 'Maliýe maglumatlaryny görmek'],
  INSURANCE_OPERATOR: ['Оператор страхования', 'Ätiýaçlandyryş operatory'],
}

export function AccessWorkspace() {
  const { access, can } = useEffectiveAccess()
  const { pick, locale } = useLanguage()
  const { regionName, categoryName } = useScopeLabels()
  if (!access) return null
  return <Panel title={pick('Мои права', 'Meniň ygtyýarlarym')}>
    <p>{pick('Каждое назначение действует в указанных регионах и категориях. У записи могут быть дополнительные ограничения.',
      'Her bir belleme görkezilen sebitlerde we kategoriýalarda hereket edýär. Ýazgyny goşmaça çäklendirmeler saklap biler.')}</p>
    {access.rules.length === 0 && <p>{pick('Действующих назначений пока нет.', 'Häzir hereket edýän belleme ýok.')}</p>}
    <div className="op-stack">
      {access.rules.map(rule => <details className="system-access-rule" key={rule.grant_id}>
        <summary>{roleNames[rule.role] ? pick(roleNames[rule.role]![0], roleNames[rule.role]![1]) : rule.role} · {rule.region_id || rule.category_id
          ? pick('Ограниченная область', 'Çäklendirilen çäk') : pick('Все регионы и категории', 'Ähli sebitler we kategoriýalar')}</summary>
        <dl className="op-facts">
          <div><dt>{pick('Регион', 'Sebit')}</dt><dd>{rule.region_id ? regionName(rule.region_id) : pick('Все регионы', 'Ähli sebitler')}</dd></div>
          <div><dt>{pick('Категория', 'Kategoriýa')}</dt><dd>{rule.category_id ? categoryName(rule.category_id) : pick('Все категории', 'Ähli kategoriýalar')}</dd></div>
          <div><dt>{pick('Действует до', 'Hereket edýän möhleti')}</dt><dd>{rule.valid_until
            ? localDate(rule.valid_until, locale) : pick('Бессрочно', 'Möhletsiz')}</dd></div>
        </dl>
        <ul>{rule.actions.map(action => <li key={action}><code>{action}</code></li>)}</ul>
      </details>)}
    </div>
    {access.restrictions.length > 0 && <p>{pick('Действующих ограничений', 'Hereket edýän çäklendirmeler')} {access.restrictions.length}</p>}
    {can('access.grants.manage') && <p><Link to="/staff/grants">{pick('Управлять назначениями', 'Bellemeleri dolandyrmak')}</Link></p>}
  </Panel>
}
