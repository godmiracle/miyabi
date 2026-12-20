import { createFileRoute } from '@tanstack/react-router'

import { recentMoviesOptions } from '@/api/library'
import { LocalDiscoverPage } from '@/features/discover/local-page'
import { validateLocalDiscoverSearch, type LocalDiscoverSearch } from '@/features/discover/local-search'
import { LibraryPage } from '@/features/library/page'

export const Route = createFileRoute('/')({
  validateSearch: (search: Record<string, unknown>): LocalDiscoverSearch & { library?: true } => ({
    ...validateLocalDiscoverSearch(search),
    library: search.library === true || search.library === 'true' || search.library === '1' ? true : undefined
  }),
  loaderDeps: ({ search }) => ({ library: search.library }),
  loader: ({ context, deps }) => {
    if (deps.library) void context.queryClient.prefetchQuery(recentMoviesOptions())
  },
  component: HomeRoute
})

function HomeRoute() {
  const search = Route.useSearch()
  const navigate = Route.useNavigate()
  if (search.library) return <LibraryPage />
  return (
    <LocalDiscoverPage
      search={search}
      onSwitchSource={() => void navigate({ to: '/discover', search: { source: 'javdb' } })}
      onSearchChange={(next, options) =>
        void navigate({ search: { ...search, ...next, library: undefined }, resetScroll: false, replace: options?.replace })
      }
    />
  )
}
