import { createFileRoute } from '@tanstack/react-router'

import { Button } from '@/components/ui/button'
import { LocalDiscoverPage } from '@/features/discover/local-page'
import { resolveDiscoverSource, validateLocalDiscoverSearch, type LocalDiscoverSearch } from '@/features/discover/local-search'
import { DiscoverPage } from '@/features/discover/page'
import { validateDiscoverSearch, type DiscoverSearch } from '@/features/discover/search'

export const Route = createFileRoute('/discover')({
  validateSearch: (search: Record<string, unknown>): DiscoverSearch & LocalDiscoverSearch & { source: 'local' | 'javdb' } => ({
    ...validateDiscoverSearch(search), ...validateLocalDiscoverSearch(search), source: resolveDiscoverSource(search)
  }),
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
        onSearchChange={(next, options) =>
          void navigate({ search: { ...search, ...next, source: 'local' }, resetScroll: false, replace: options?.replace })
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
