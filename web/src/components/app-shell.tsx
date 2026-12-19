import { useEffect, useState, type PropsWithChildren } from 'react'

import { javdbStatusLabel, useJavDBStatus } from '@/api/javdb'
import { SearchDialog } from '@/components/app-search'
import { Toaster } from '@/components/ui/sonner'
import { ViewerHeader } from '@/features/discover/viewer-header'
import { usePlayMovie } from '@/features/library/player-dialog-lazy'
import { TaskEventsProvider } from '@/features/tasks/task-events'
import { TaskNotifications } from '@/features/tasks/task-notifications'
import { useTheme } from '@/stores/theme'

export function AppShell({ children }: PropsWithChildren) {
  const [searchOpen, setSearchOpen] = useState(false)
  const playMovie = usePlayMovie()
  const { resolvedTheme } = useTheme()

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      if (!(event.metaKey || event.ctrlKey) || event.altKey || event.shiftKey) return
      if (event.key.toLowerCase() !== 'j') return
      event.preventDefault()
      setSearchOpen(true)
    }
    window.addEventListener('keydown', handleKeyDown)
    return () => window.removeEventListener('keydown', handleKeyDown)
  }, [])

  return (
    <TaskEventsProvider>
      <div className="avd-viewer" data-avd-theme={resolvedTheme}>
        <ViewerHeader stat={<JavDBStatus />} onOpenSearch={() => setSearchOpen(true)} />
        <main className="avd-feature-page">{children}</main>
      </div>
      <SearchDialog open={searchOpen} onOpenChange={setSearchOpen} onPlay={playMovie} />
      <Toaster position="top-right" closeButton duration={6000} />
      <TaskNotifications />
    </TaskEventsProvider>
  )
}

function JavDBStatus() {
  const status = useJavDBStatus()
  return status.data ? javdbStatusLabel(status.data) : null
}
