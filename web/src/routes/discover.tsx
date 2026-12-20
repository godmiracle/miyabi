import { createFileRoute } from '@tanstack/react-router'

import { Button } from '@/components/ui/button'
import { DiscoverPage } from '@/features/discover/page'
import { validateDiscoverSearch, type DiscoverSearch } from '@/features/discover/search'

export const Route = createFileRoute('/discover')({
  validateSearch: (search: Record<string, unknown>): DiscoverSearch & { source: 'javdb' } => ({
    ...validateDiscoverSearch(search), source: 'javdb'
  }),
  component: DiscoverRoute
})

function DiscoverRoute() {
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  return (
    <DiscoverPage
      search={search}
      sourceControl={
        <Button variant="outline" onClick={() => void navigate({ to: '/', search: {} })}>
          切换到本地作品
        </Button>
      }
      onSearchChange={(next, options) =>
        void navigate({ search: { ...next, source: 'javdb' }, resetScroll: false, replace: options?.replace })
      }
    />
  )
}
