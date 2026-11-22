import { createContext, useContext, useEffect, useMemo, useState, type ReactNode } from 'react'

export type Locale = 'ru' | 'tk'

type Language = {
  locale: Locale
  setLocale: (locale: Locale) => void
  pick: (russian: string, turkmen: string) => string
}

const LanguageContext = createContext<Language | null>(null)
const localeKey = 'hyzmat-admin-language'

function savedLocale(): Locale {
  try {
    return localStorage.getItem(localeKey) === 'tk' ? 'tk' : 'ru'
  } catch {
    return 'ru'
  }
}

export function LanguageProvider({ children }: { children: ReactNode }) {
  const [locale, setLocale] = useState<Locale>(savedLocale)
  useEffect(() => {
    document.documentElement.lang = locale
    try {
      localStorage.setItem(localeKey, locale)
    } catch {
      // The preference is still available for the current page.
    }
  }, [locale])
  const value = useMemo<Language>(() => ({
    locale,
    setLocale,
    pick: (russian, turkmen) => locale === 'ru' ? russian : turkmen,
  }), [locale])
  return <LanguageContext.Provider value={value}>{children}</LanguageContext.Provider>
}

export function useLanguage() {
  const context = useContext(LanguageContext)
  if (!context) throw new Error('LanguageProvider is required.')
  return context
}
