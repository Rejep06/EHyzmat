import { useEffect } from 'react'
import { useSearchParams } from 'react-router-dom'
import { ApiError } from '../api/http'

export function useOrderCursorReset(error: unknown) {
  const [search, setSearch] = useSearchParams()
  useEffect(() => {
    if (!search.has('cursor') || !(error instanceof ApiError)) return
    if (error.status !== 400 && error.code !== 'ACCESS_CHANGED') return
    const filters = new URLSearchParams(search)
    filters.delete('cursor')
    setSearch(filters, { replace: true })
  }, [error, search, setSearch])
}
