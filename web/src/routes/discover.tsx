import { createFileRoute } from '@tanstack/react-router'

import { Button } from '@/components/ui/button'
import { LocalDiscoverPage } from '@/features/discover/local-page'
import { validateLocalDiscoverSearch, type LocalDiscoverSearch } from '@/features/discover/local-search'
import { DiscoverPage } from '@/features/discover/page'
import { validateDiscoverSearch, type DiscoverSearch } from '@/features/discover/search'

export const Route = createFileRoute('/discover')({
  validateSearch: (search: Record<string, unknown>): DiscoverSearch & LocalDiscoverSearch & { source?: 'local' | 'javdb' } => {
    const legacyKeys = ['view', 'releasedPage', 'upcomingPage', 'categoryPage', 'zone', 'categoryID', 'tagID', 'main']
    const legacyJavdb = legacyKeys.some(key => search[key] !== undefined)
    const source = search.source === 'local' ? 'local' : search.source === 'javdb' || legacyJavdb ? 'javdb' : undefined
    return { ...validateDiscoverSearch(search), ...validateLocalDiscoverSearch(search), source }
  },
  component: DiscoverRoute
})

function DiscoverRoute() {
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  if (search.source !== 'javdb') {
    return (
      <LocalDiscoverPage
        search={search}
        onSwitchSource={() => void navigate({ search: { ...search, source: 'javdb' } })}
        onSearchChange={(next, resetScroll = false) =>
          void navigate({ search: { ...search, ...next, source: 'local' }, resetScroll })
        }
      />
    )
  }
  return (
    <DiscoverPage
      search={search}
      sourceControl={
        <Button variant="outline" onClick={() => void navigate({ search: { ...search, source: 'local' } })}>
          切换到本地作品
        </Button>
      }
      onSearchChange={(next, options) =>
        void navigate({ search: { ...next, source: 'javdb' }, resetScroll: false, replace: options?.replace })
      }
    />
  )
}
