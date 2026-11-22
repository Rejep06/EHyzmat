import { fireEvent, render, screen, waitFor } from '@testing-library/react'
import { useState } from 'react'
import { beforeEach, expect, test, vi } from 'vitest'
import { ReferenceInput } from './ReferenceInput'
import { adminRequest } from '../api/http'

vi.mock('../auth/session', () => ({ useAuth: () => ({ scopeKey: 'test-scope' }) }))
vi.mock('../i18n', () => ({ useLanguage: () => ({ locale: 'ru', pick: (ru: string) => ru }) }))
vi.mock('../api/http', () => ({ adminRequest: vi.fn() }))
beforeEach(() => { vi.mocked(adminRequest).mockReset() })
const id = '11111111-1111-4111-8111-111111111111'
function Form() {
  const [value, setValue] = useState('')
  return <label>Регион<ReferenceInput kind="regions" value={value} onChange={e => setValue(e.target.value)} /></label>
}
test('choosing a region name writes its UUID and preserves the field label', async () => {
  vi.mocked(adminRequest).mockResolvedValue({ data: { results: [{ id, name_ru: 'Ашхабад', code: 'ashgabat' }], next_cursor: null }, headers: new Headers(), requestId: null })
  render(<Form />)
  fireEvent.click(screen.getByRole('button', { name: 'Выбрать по названию' }))
  fireEvent.click(await screen.findByRole('button', { name: 'Ашхабад · ashgabat' }))
  expect(screen.getByLabelText('Регион', { exact: true })).toHaveValue(id)
  expect(screen.getByText('Ашхабад', { exact: true })).toBeVisible()
})
test('failed lookup does not manufacture IDs or clear an existing value', async () => {
  vi.mocked(adminRequest).mockRejectedValue(new Error('Forbidden'))
  render(<label>Город<ReferenceInput kind="cities" defaultValue={id} /></label>)
  fireEvent.click(screen.getByRole('button', { name: 'Выбрать по названию' }))
  await waitFor(() => expect(screen.getByRole('alert')).toBeVisible())
  expect(screen.getByLabelText('Город', { exact: true })).toHaveValue(id)
})
