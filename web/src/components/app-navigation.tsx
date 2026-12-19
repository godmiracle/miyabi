import { Link } from '@tanstack/react-router'
import {
  BookmarkIcon,
  ClapperboardIcon,
  CompassIcon,
  FilmIcon,
  HistoryIcon,
  SearchIcon,
  SettingsIcon,
  UsersIcon,
  type LucideIcon
} from 'lucide-react'

import {
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
  useSidebar
} from '@/components/ui/sidebar'

type AppNavItem = {
  label: string
  icon: LucideIcon
  to:
    | '/'
    | '/movies'
    | '/actors'
    | '/history'
    | '/discover'
    | '/search'
    | '/subscriptions'
    | '/settings'
}

export const APP_NAV_ITEMS: readonly AppNavItem[] = [
  { label: '媒体库', icon: FilmIcon, to: '/' },
  { label: '影片', icon: ClapperboardIcon, to: '/movies' },
  { label: '演员', icon: UsersIcon, to: '/actors' },
  { label: '关注', icon: BookmarkIcon, to: '/subscriptions' },
  { label: '探索', icon: CompassIcon, to: '/discover' },
  { label: '搜索', icon: SearchIcon, to: '/search' },
  { label: '观看历史', icon: HistoryIcon, to: '/history' },
  { label: '设置', icon: SettingsIcon, to: '/settings' }
]

export function AppNavigation() {
  const { setOpenMobile } = useSidebar()

  return (
    <SidebarMenu className="gap-1">
      {APP_NAV_ITEMS.map(item => (
        <SidebarMenuItem key={item.to}>
          <SidebarMenuButton
            render={item.to === '/' ? (
              <Link to="/" search={{ library: true }} activeOptions={{ exact: true, includeSearch: true }}
                activeProps={{ 'data-active': '' }} onClick={() => setOpenMobile(false)} />
            ) : (
              <Link to={item.to} activeOptions={{ includeSearch: false }}
                activeProps={{ 'data-active': '' }} onClick={() => setOpenMobile(false)} />
            )}
            tooltip={item.label}
          >
            <item.icon aria-hidden="true" />
            <span>{item.label}</span>
          </SidebarMenuButton>
        </SidebarMenuItem>
      ))}
    </SidebarMenu>
  )
}
