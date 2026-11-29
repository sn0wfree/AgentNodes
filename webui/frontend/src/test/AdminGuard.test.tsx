// AdminGuard — 路由鉴权守卫（此前零覆盖）。
//
// 三个分支必须分别锁住：
//   1. 无 token        → 重定向 /login
//   2. 有 token 但非 admin → 重定向 /
//   3. admin          → 渲染 children
import { describe, it, expect, beforeEach } from 'vitest'
import { render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'
import { AdminGuard } from '../components/auth/AdminGuard'
import { useAuthStore } from '../stores/auth'

function renderGuard(initialPath = '/admin') {
  return render(
    <MemoryRouter initialEntries={[initialPath]}>
      <Routes>
        <Route
          path="/admin"
          element={
            <AdminGuard>
              <div data-testid="admin-content">ADMIN AREA</div>
            </AdminGuard>
          }
        />
        <Route path="/login" element={<div data-testid="login-page">LOGIN</div>} />
        <Route path="/" element={<div data-testid="home-page">HOME</div>} />
      </Routes>
    </MemoryRouter>,
  )
}

describe('AdminGuard', () => {
  beforeEach(() => {
    useAuthStore.setState({ token: null, user: null })
  })

  it('redirects to /login when there is no token', () => {
    renderGuard()
    expect(screen.getByTestId('login-page')).toBeTruthy()
    expect(screen.queryByTestId('admin-content')).toBeNull()
  })

  it('redirects to home when the user is not an admin', () => {
    useAuthStore.setState({
      token: 'tok-1',
      user: { id: 'u1', username: 'alice', display_name: 'Alice', role: 'user' },
    })
    renderGuard()
    expect(screen.getByTestId('home-page')).toBeTruthy()
    expect(screen.queryByTestId('admin-content')).toBeNull()
  })

  it('redirects to home when the user has no role at all', () => {
    useAuthStore.setState({
      token: 'tok-1',
      user: { id: 'u1', username: 'alice', display_name: 'Alice' },
    })
    renderGuard()
    expect(screen.getByTestId('home-page')).toBeTruthy()
  })

  it('renders children for an admin user', () => {
    useAuthStore.setState({
      token: 'tok-1',
      user: { id: 'u1', username: 'root', display_name: 'Root', role: 'admin' },
    })
    renderGuard()
    expect(screen.getByTestId('admin-content')).toBeTruthy()
    expect(screen.queryByTestId('login-page')).toBeNull()
  })
})
