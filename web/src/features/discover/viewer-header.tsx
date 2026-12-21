import { Link } from '@tanstack/react-router'
import { FilmIcon, MoonIcon, SearchIcon, SunIcon } from 'lucide-react'
import type { ReactNode } from 'react'

import { useTheme } from '@/stores/theme'

import './local-viewer.css'

export function ViewerHeader({
  children,
  stat,
  onHome,
  onSwitchSource,
  onOpenUpdates,
  onOpenSearch
}: {
  children?: ReactNode
  stat?: ReactNode
  onHome?: () => void
  onSwitchSource?: () => void
  onOpenUpdates?: () => void
  onOpenSearch?: () => void
}) {
  const { resolvedTheme, setTheme } = useTheme()

  return (
    <header className="avd-header">
      <Link to="/" search={{}} className="avd-logo">
        <FilmIcon size={17} aria-hidden="true" /><span>AV</span> Atlas
      </Link>
      {children}
      <div className="avd-header-spacer" />
      <div className={`avd-header-group ${onHome ? 'avd-home-group' : ''}`}>
        {onHome ? (
          <button type="button" className="avd-button active" onClick={onHome}>全部</button>
        ) : (
          <Link to="/" search={{}} className="avd-button">全部作品</Link>
        )}
      </div>
      {stat ? <span className="avd-header-stat">{stat}</span> : null}
      <div className="avd-header-spacer" />
      {onOpenSearch ? (
        <button type="button" className="avd-button" onClick={onOpenSearch} title="搜索媒体库（⌘ / Ctrl + J）">
          <SearchIcon size={15} aria-hidden="true" /> 搜索
        </button>
      ) : null}
      <details className="avd-toolbox" onClick={event => {
        if (event.target instanceof Element && event.target.closest('a, button')) event.currentTarget.open = false
      }}>
        <summary className="avd-button">工具箱 ▾</summary>
        <div className="avd-toolbox-menu">
          {onOpenUpdates ? <button type="button" onClick={onOpenUpdates}>数据更新</button> : null}
          <Link to="/" search={{ library: true }}>媒体库</Link>
          <Link to="/movies">影片</Link>
          <Link to="/actors">演员</Link>
          <Link to="/subscriptions">关注</Link>
          {onSwitchSource ? (
            <button type="button" onClick={onSwitchSource}>JavDB 探索</button>
          ) : (
            <Link to="/discover" search={{ source: 'javdb' }}>JavDB 探索</Link>
          )}
          <Link to="/search">搜索</Link>
          <Link to="/history">观看历史</Link>
          <Link to="/settings">设置</Link>
        </div>
      </details>
      <button
        type="button"
        className="avd-button"
        onClick={() => setTheme(resolvedTheme === 'light' ? 'dark' : 'light')}
        aria-label="切换明暗主题"
        title="切换明暗主题"
      >
        {resolvedTheme === 'light' ? <MoonIcon size={15} /> : <SunIcon size={15} />}
      </button>
    </header>
  )
}
