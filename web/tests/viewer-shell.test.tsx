import assert from 'node:assert/strict'
import type { PropsWithChildren } from 'react'
import { renderToStaticMarkup } from 'react-dom/server'
import { test, vi } from 'vitest'

import { AppShell } from '@/components/app-shell'
import { ViewerHeader } from '@/features/discover/viewer-header'

vi.mock('@tanstack/react-router', () => ({
  Link: ({ to, children, className }: PropsWithChildren<{ to: string; className?: string }>) => (
    <a href={to} className={className}>{children}</a>
  )
}))
vi.mock('@/stores/theme', () => ({ useTheme: () => ({ resolvedTheme: 'light', setTheme: vi.fn() }) }))
vi.mock('@/api/javdb', () => ({
  useJavDBStatus: () => ({ data: { authenticated: true } }),
  javdbStatusLabel: () => 'JavDB 已登录'
}))
vi.mock('@/components/app-search', () => ({ SearchDialog: () => null }))
vi.mock('@/components/ui/sonner', () => ({ Toaster: () => null }))
vi.mock('@/features/library/player-dialog-lazy', () => ({ usePlayMovie: () => vi.fn() }))
vi.mock('@/features/tasks/task-events', () => ({ TaskEventsProvider: ({ children }: PropsWithChildren) => children }))
vi.mock('@/features/tasks/task-notifications', () => ({ TaskNotifications: () => null }))

test('viewer header keeps the local catalogue and all original feature entrances', () => {
  const html = renderToStaticMarkup(<ViewerHeader onHome={() => {}} onSwitchSource={() => {}} />)
  assert.match(html, /AV.*Atlas/)
  assert.match(html, /工具箱/)
  assert.match(html, /JavDB 探索/)
  for (const route of ['/', '/movies', '/actors', '/subscriptions', '/search', '/history', '/settings']) {
    assert.ok(html.includes(`href="${route}"`), `missing feature route ${route}`)
  }
})

test('feature pages use the viewer shell rather than the old sidebar', () => {
  const html = renderToStaticMarkup(<AppShell><p>功能页内容</p></AppShell>)
  assert.match(html, /class="avd-viewer"/)
  assert.match(html, /class="avd-header"/)
  assert.match(html, /功能页内容/)
  assert.match(html, /JavDB 已登录/)
  assert.doesNotMatch(html, /data-sidebar|Miyabi/)
})
