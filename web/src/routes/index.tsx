import { createFileRoute, redirect } from '@tanstack/react-router'

import { recentMoviesOptions } from '@/api/library'
import { LibraryPage } from '@/features/library/page'

export const Route = createFileRoute('/')({
  validateSearch: (search: Record<string, unknown>): { library?: true } => ({
    library: search.library === true || search.library === 'true' || search.library === '1' ? true : undefined
  }),
  beforeLoad: ({ search }) => {
    if (!search.library) throw redirect({ to: '/discover', search: { source: 'local' }, replace: true })
  },
  loader: ({ context }) => {
    void context.queryClient.prefetchQuery(recentMoviesOptions())
  },
  component: LibraryPage
})
