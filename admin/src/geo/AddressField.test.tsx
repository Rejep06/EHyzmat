import { fireEvent, render, screen } from '@testing-library/react'
import { beforeEach, expect, test, vi } from 'vitest'
import { AddressField } from './AddressField'
import { adminRequest } from '../api/http'

vi.mock('../i18n', () => ({ useLanguage: () => ({ locale: 'ru', pick: (ru: string) => ru }) }))
vi.mock('../api/http', () => ({ adminRequest: vi.fn(), apiErrorMessage: () => 'Ошибка поиска' }))
beforeEach(() => { vi.mocked(adminRequest).mockReset() })
test('search is explicit and selecting a result supplies real provider coordinates', async () => {
  const place = { label: 'Учебный адрес', latitude: 37.95, longitude: 58.38, source: 'nominatim' as const, attribution: 'OSM' }
  vi.mocked(adminRequest).mockResolvedValue({ data: { results: [place] }, headers: new Headers(), requestId: null })
  const selected = vi.fn()
  render(<AddressField label="A · Откуда" city="Ашхабад" enabled selected="" onSelect={selected} />)
  fireEvent.change(screen.getByLabelText('A · Откуда'), { target: { value: 'Вокзал' } })
  expect(adminRequest).not.toHaveBeenCalled()
  fireEvent.click(screen.getByRole('button', { name: 'Найти' }))
  fireEvent.click(await screen.findByRole('button', { name: place.label }))
  expect(selected).toHaveBeenCalledWith(place)
  expect(adminRequest).toHaveBeenCalledWith('/api/v1/admin/geo/search', expect.objectContaining({ body: { query: 'Вокзал, Ашхабад', language: 'ru' } }))
})
test('empty results explain the manual map selection fallback', async () => {
  vi.mocked(adminRequest).mockResolvedValue({ data: { results: [] }, headers: new Headers(), requestId: null })
  render(<AddressField label="B · Куда" city="" enabled selected="" onSelect={vi.fn()} />)
  fireEvent.change(screen.getByLabelText('B · Куда'), { target: { value: 'Нет такого адреса' } })
  fireEvent.click(screen.getByRole('button', { name: 'Найти' }))
  expect(await screen.findByRole('status')).toHaveTextContent('Адреса нет в базе')
})
