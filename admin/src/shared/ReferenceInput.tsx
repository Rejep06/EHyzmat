import { forwardRef, useEffect, useLayoutEffect, useId, useRef, useState, type ChangeEvent, type InputHTMLAttributes } from 'react'
import { useAuth } from '../auth/session'
import { adminRequest } from '../api/http'
import { useLanguage } from '../i18n'
import '../launch/launch.css'

type Kind = 'regions' | 'cities' | 'categories' | 'service-areas'
type Item = { id: string; name_ru?: string; name_tk?: string; code?: string }
type Page = { results: Item[]; next_cursor: string | null }
type Props = InputHTMLAttributes<HTMLInputElement> & { kind: Kind }

/** Existing field keeps its UUID contract. The selector supplies UUIDs from names. */
export const ReferenceInput = forwardRef<HTMLInputElement, Props>(function ReferenceInput({ kind, ...props }, forwardedRef) {
  const { pick, locale } = useLanguage()
  const { scopeKey } = useAuth()
  const [open, setOpen] = useState(false)
  const [filter, setFilter] = useState('')
  const [rows, setRows] = useState<Item[]>([])
  const [cursor, setCursor] = useState<string | null>(null)
  const [loaded, setLoaded] = useState(false)
  const [busy, setBusy] = useState(false)
  const [failed, setFailed] = useState(false)
  const [chosen, setChosen] = useState('')
  const input = useRef<HTMLInputElement | null>(null)
  const controller = useRef<AbortController | null>(null)
  const id = useId()
  const [fieldLabel, setFieldLabel] = useState<string | undefined>(props['aria-label'])
  useLayoutEffect(() => {
    const label = input.current?.closest('label')
    const text = label && Array.from(label.childNodes).filter(node => node.nodeType === Node.TEXT_NODE).map(node => node.textContent).join(' ').trim()
    if (!props['aria-label'] && text) setFieldLabel(text)
  }, [locale, props['aria-label']])
  const name = (item: Item) => (locale === 'tk' ? item.name_tk : item.name_ru) || item.name_ru || item.code || item.id
  useEffect(() => {
    setRows([]); setCursor(null); setLoaded(false); setOpen(false); setChosen('')
    controller.current?.abort()
    return () => controller.current?.abort()
  }, [kind, scopeKey])
  async function load(next: string | null = null) {
    controller.current?.abort()
    const abort = new AbortController(); controller.current = abort
    setBusy(true); setFailed(false)
    try {
      const query = new URLSearchParams({ limit: '100' })
      if (next) query.set('cursor', next)
      const { data } = await adminRequest<Page>(`/api/v1/admin/${kind}?${query}`, { signal: abort.signal })
      if (!abort.signal.aborted) {
        setRows(previous => next ? [...previous, ...data.results] : data.results)
        setCursor(data.next_cursor); setLoaded(true)
      }
    } catch { if (!abort.signal.aborted) setFailed(true) }
    finally { if (!abort.signal.aborted) setBusy(false) }
  }
  function select(item: Item) {
    if (!input.current || props.readOnly || props.disabled) return
    input.current.value = item.id
    props.onChange?.({ target: input.current, currentTarget: input.current, type: 'change' } as ChangeEvent<HTMLInputElement>)
    setChosen(name(item)); setOpen(false)
    input.current.focus()
  }
  const visible = rows.filter(row => `${name(row)} ${row.code ?? ''} ${row.id}`.toLocaleLowerCase().includes(filter.toLocaleLowerCase()))
  return <span className="reference-field">
    <input {...props} aria-label={props['aria-label'] ?? fieldLabel} ref={node => {
      input.current = node
      if (typeof forwardedRef === 'function') forwardedRef(node)
      else if (forwardedRef) forwardedRef.current = node
    }} onChange={event => { setChosen(''); props.onChange?.(event) }} />
    {chosen && <span className="reference-name">{chosen}</span>}
    {!props.readOnly && <button type="button" className="button button-secondary" disabled={props.disabled} aria-expanded={open} aria-controls={id}
      onClick={event => { event.preventDefault(); setOpen(!open); if (!loaded && !busy) void load() }}>{pick('Выбрать по названию', 'Ady boýunça saýlamak')}</button>}
    {open && <span id={id} className="reference-picker" role="group" aria-label={pick('Выбор из справочника', 'Sanawdan saýlamak')}>
      <input aria-label={pick('Поиск по названию', 'Ady boýunça gözleg')} value={filter} onChange={event => setFilter(event.target.value)} placeholder={pick('Начните вводить название…', 'Adyny ýazyp başlaň…')} />
      {busy && <span role="status">{pick('Загрузка…', 'Ýüklenýär…')}</span>}
      {failed && <span role="alert">{pick('Не удалось прочитать справочник. Проверьте доступ или повторите.', 'Sanaw okalmady. Ygtyýary barlaň ýa-da gaýtalaň.')} <button type="button" onClick={() => void load() }>{pick('Повторить', 'Gaýtala')}</button></span>}
      {!failed && visible.map(row => <button key={row.id} type="button" onClick={event => { event.preventDefault(); select(row) }}>{name(row)}{row.code ? ` · ${row.code}` : ''}</button>)}
      {loaded && !visible.length && <span>{pick('Не найдено на загруженных страницах.', 'Ýüklenen sahypalarda tapylmady.')}</span>}
      {cursor && <button type="button" disabled={busy} onClick={() => void load(cursor)}>{pick('Загрузить следующие варианты', 'Indiki görnüşleri ýüklemek')}</button>}
      <button type="button" onClick={() => setOpen(false)}>{pick('Закрыть выбор', 'Saýlawy ýapmak')}</button>
    </span>}
    <span className="reference-help">{pick('Выберите название — идентификатор заполнится автоматически. ID можно вставить вручную.', 'Ady saýlaň — ID awtomatik doldurylýar. ID el bilen hem girizilip bilner.')}</span>
  </span>
})
