import { Link, useParams } from 'react-router-dom'
import { useState } from 'react'
import { z } from 'zod'
import type { components } from '../api/schema'
import { useAuth } from '../auth/session'
import { useLanguage } from '../i18n'
import { formatDate } from '../users/verification-presentation'
import { catalogApi, useCatalogCommand, useCatalogPage, useCatalogRead, type CommandState, type Proposal, type ProposalInput } from './catalog-api'
import {
  BackTo, CatalogField, CatalogPager, CatalogPageStatus, CatalogPanel, CommandNotice, InvalidFields,
  localizedWorkflow, useCatalogForm, uuid,
} from './catalog-ui'
type Review = components['schemas']['AdminProposalReview']
type Step = components['schemas']['AdminProposalStepInputToStatusEnum']
const reviewSteps = ['IN_REVIEW', 'NEEDS_INFORMATION', 'APPROVED', 'REJECTED'] as const satisfies readonly Step[]

function statusLabel(state: string, pick: ReturnType<typeof useLanguage>['pick']) {
  switch (state) {
    case 'DRAFT': return pick('Черновик', 'Garalama')
    case 'SUBMITTED': return pick('Подано', 'Iberildi')
    case 'IN_REVIEW': return pick('На рассмотрении', 'Seredilýär')
    case 'NEEDS_INFORMATION': return pick('Нужны уточнения', 'Goşmaça maglumat gerek')
    case 'APPROVED': return pick('Идея одобрена', 'Pikir tassyklandy')
    case 'REJECTED': return pick('Отклонено', 'Ret edildi')
    default: return state
  }
}

export function ProposalList() {
  const { pick, locale } = useLanguage()
  const { query, page, cursor, changeCursor } = useCatalogPage<Proposal>(catalogApi.proposals)
  return (
    <CatalogPanel title={pick('Предложения новых категорий', 'Täze kategoriýa teklipleri')}>
      <CatalogPageStatus query={query} hasRows={page ? !!page.results.length : undefined} />
      {page && <ul className="catalog-rows">
        {page.results.map((proposal) => (
          <li key={proposal.id}>
            <div><Link to={`/catalog/proposals/${proposal.id}`}>{proposal.name}</Link>
              <div className="verification-muted">{formatDate(proposal.updated_at, locale)} · Asia/Ashgabat</div></div>
            <span>{statusLabel(proposal.status, pick)}</span>
          </li>
        ))}
      </ul>}
      {page && <CatalogPager cursor={cursor} next={page.next_cursor} change={changeCursor} />}
    </CatalogPanel>
  )
}

function ProposalReview({ proposal, command }: { proposal: Proposal; command: CommandState }) {
  const { pick, locale } = useLanguage()
  const [cursor, setCursor] = useState<string | undefined>()
  const path = catalogApi.proposal(proposal.id) + '/review'
  const query = useCatalogRead<Review>(cursor ? path + '?' + new URLSearchParams({ cursor }) : path)
  const data = !query.isError && query.isFetchedAfterMount && proposal.version === query.data?.data.version
    ? query.data.data : undefined
  const etag = query.data?.headers.get('ETag')
  const allowed = reviewSteps.filter(step => data?.available_actions.includes(step))
  const formSchema = z.object({
    to_status: z.enum(reviewSteps).refine((step) => allowed.includes(step)),
    reason: z.string().trim().min(1).max(1000),
  })
  const form = useCatalogForm(formSchema, (body: ProposalInput) => {
    if (etag && data && !query.isFetching) void command.execute({
      path: catalogApi.proposal(proposal.id) + '/transition', method: 'POST', etag, body, idempotent: true,
    })
  })

  return (
    <CatalogPanel title={pick('Рассмотрение идеи', 'Pikire seretmek')}>
      <p className="verification-muted">{pick('Одобрение идеи само по себе не публикует категорию и не назначает управляющего.', 'Pikiri tassyklamak kategoriýany awtomatiki çap etmeýär ýa-da dolandyryjyny bellemeýär.')}</p>
      <CatalogPageStatus query={query} hasRows={query.isSuccess || undefined} />
      {data?.action_blocker === 'OWN_PROPOSAL' && <p>{pick('Своё предложение рассматривать нельзя.', 'Öz teklibiňize seretmäge rugsat ýok.')}</p>}
      {data?.action_blocker === 'ASSIGNED_TO_ANOTHER' && <p>{pick('Предложение уже проверяет другой сотрудник.', 'Teklibi başga işgär barlaýar.')}</p>}
      {data?.action_blocker === 'INVALID_TRANSITION' && <p>{pick('Рассмотрение завершено или сейчас ожидается ответ заявителя.',
        'Barlag tamamlandy ýa-da arza berijiniň jogaby garaşylýar.')}</p>}
      {allowed.length > 0 && <form className="catalog-form" onSubmit={form.onSubmit} key={proposal.status}>
          <fieldset disabled={!etag || query.isFetching || command.busy || command.unknown}>
            <CatalogField label={pick('Действие по предложению', 'Teklip boýunça hereket')}>
              <select name="to_status" required aria-invalid={form.invalidFields.includes('to_status')}>
                <option value="">{pick('Выберите действие', 'Hereketi saýlaň')}</option>
                {allowed.map((status) => <option key={status} value={status}>{statusLabel(status, pick)}</option>)}
              </select>
            </CatalogField>
            <CatalogField label={pick('Причина решения', 'Kararyň sebäbi')}>
              <textarea name="reason" maxLength={1000} rows={3} required aria-invalid={form.invalidFields.includes('reason')} />
            </CatalogField>
            <InvalidFields count={form.invalidFields.length} />
            <button type="submit" className="button button-primary">{pick('Подтвердить переход', 'Geçişi tassyklamak')}</button>
          </fieldset>
        </form>}
      {data && <details open={data.history.length > 0}>
        <summary>{pick('История рассмотрения', 'Barlag taryhy')}</summary>
        {data.history.length ? <ul className="catalog-rows">{data.history.map(step => <li key={step.version}>
          <div><strong>{statusLabel(step.to_status, pick)}</strong><p>{step.reason}</p></div>
          <span>{formatDate(step.occurred_at, locale)}</span>
        </li>)}</ul> : <p>{pick('Решений пока нет.', 'Häzir karar ýok.')}</p>}
        <CatalogPager cursor={cursor ?? null} next={data.next_cursor} change={setCursor} />
      </details>}
    </CatalogPanel>
  )
}

function Detail({ id }: { id: string }) {
  const { pick, locale } = useLanguage()
  const path = uuid.safeParse(id).success ? catalogApi.proposal(id) : null
  const query = useCatalogRead<Proposal>(path)
  const command = useCatalogCommand(`proposal:${id}`)
  const proposal = !query.isError && query.isFetchedAfterMount ? query.data?.data : undefined
  return (
    <div className="catalog-stack">
      <BackTo to="/catalog/proposals" label={pick('К списку предложений', 'Teklipleriň sanawyna')} />
      {path ? <CatalogPageStatus query={query} hasRows={!!proposal} /> : <p role="alert">{pick('Некорректный ID предложения.', 'Teklibiň ID-si nädogry.')}</p>}
      {proposal && <div hidden={query.isFetching}><div className="catalog-stack">
        <CatalogPanel title={proposal.name}>
          <dl className="catalog-facts">
            <div><dt>{pick('Статус', 'Ýagdaý')}</dt><dd>{statusLabel(proposal.status, pick)}</dd></div>
            <div><dt>{pick('Версия', 'Wersiýa')}</dt><dd>{proposal.version}</dd></div>
            <div><dt>{pick('ID заявителя', 'Arza berijiniň ID-si')}</dt><dd>{proposal.owner_id}</dd></div>
            <div><dt>{pick('Регион', 'Sebit')}</dt><dd>{proposal.region ?? '—'}</dd></div>
            <div><dt>{pick('Группа', 'Topar')}</dt><dd>{proposal.group}</dd></div>
            <div><dt>{pick('Родительская категория', 'Baş kategoriýa')}</dt><dd>{proposal.parent_category ?? '—'}</dd></div>
            <div><dt>{pick('Сценарий', 'Ssenariý')}</dt><dd>{proposal.workflow ? localizedWorkflow(proposal.workflow, pick) : (proposal.proposed_workflow || '—')}</dd></div>
            <div><dt>{pick('Заявитель хочет управлять категорией', 'Arza beriji kategoriýany dolandyrmak isleýär')}</dt><dd>{proposal.wants_to_manage ? pick('Да', 'Hawa') : pick('Нет', 'Ýok')}</dd></div>
            <div><dt>{pick('Создано', 'Döredildi')} · Asia/Ashgabat</dt><dd>{formatDate(proposal.created_at, locale)}</dd></div>
            <div><dt>{pick('Обновлено', 'Täzelendi')} · Asia/Ashgabat</dt><dd>{formatDate(proposal.updated_at, locale)}</dd></div>
          </dl>
          <h3>{pick('Описание', 'Düşündiriş')}</h3><p className="verification-decision-reason">{proposal.description}</p>
          <h3>{pick('Дополнительные требования', 'Goşmaça talaplar')}</h3><p className="verification-decision-reason">{proposal.additional_requirements || '—'}</p>
        </CatalogPanel>
        <ProposalReview key={proposal.version} proposal={proposal} command={command} />
      </div></div>}
      {proposal && <CommandNotice command={command} />}
    </div>
  )
}

export function ProposalView() {
  const { id } = useParams()
  const { scopeKey } = useAuth()
  return id ? <Detail key={scopeKey + ':' + id} id={id} /> : null
}
