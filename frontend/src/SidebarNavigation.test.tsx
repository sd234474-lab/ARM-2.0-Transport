// @vitest-environment jsdom
import { act } from 'react';
import { createRoot } from 'react-dom/client';
import { MemoryRouter } from 'react-router-dom';
import { Camera, Layers, Trash2, Users } from 'lucide-react';
import { expect, it, vi } from 'vitest';
import SidebarNavigation from './SidebarNavigation';

it('keeps daily links visible and expands management for an active destination', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const host = document.createElement('div');
  document.body.append(host);
  const root = createRoot(host);
  try {
    await act(async () => root.render(<MemoryRouter initialEntries={['/photos']}>
      <SidebarNavigation links={[{to: '/photos', label: 'Фотографии', Icon: Camera},
        {to: '/users', label: 'Сотрудники', Icon: Users, group: 'management'}]}
        order={['/users', '/photos']} collapsed={false} toggle={() => {}} onSaved={() => {}}/>
    </MemoryRouter>));
    const photos = host.querySelector('[aria-label="Фотографии"]');
    const employees = host.querySelector('[aria-label="Сотрудники"]') as HTMLAnchorElement;
    const management = host.querySelector('[aria-label="Управление"]') as HTMLButtonElement;
    expect(photos?.closest('[hidden]')).toBeNull();
    expect(employees.closest('[hidden]')).not.toBeNull();
    await act(async () => management.click());
    expect(employees.closest('[hidden]')).toBeNull();
    await act(async () => employees.click());
    expect(employees.getAttribute('aria-current')).toBe('page');
    expect(management.getAttribute('aria-expanded')).toBe('true');
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});

it('opens an ARM action from its own submenu and keeps the catalog entry as a link', async () => {
  vi.stubGlobal('IS_REACT_ACT_ENVIRONMENT', true);
  const host = document.createElement('div');
  document.body.append(host);
  const root = createRoot(host);
  const arm2 = {to: '/arm2', label: 'ARM 2.0', Icon: Layers};
  const deletion = {to: '/arm2/deletion', label: 'Удаление объектов', Icon: Trash2};
  const onNavigate = vi.fn();
  const render = (allowed: boolean) => act(async () => root.render(<MemoryRouter initialEntries={['/arm2/cp']}>
    <SidebarNavigation links={[{...arm2, sublinks: allowed ? [deletion] : undefined}]}
      order={[]} collapsed={false} toggle={() => {}} onSaved={() => {}} onNavigate={onNavigate}/>
  </MemoryRouter>));
  try {
    await render(false);
    expect(host.querySelector('a[href="/arm2/deletion"]')).toBeNull();
    expect(host.querySelector('button[aria-label^="Подменю"]')).toBeNull();
    await render(true);
    const parent = host.querySelector<HTMLAnchorElement>('a[href="/arm2"]')!;
    const child = host.querySelector<HTMLAnchorElement>('a[href="/arm2/deletion"]')!;
    const toggle = host.querySelector<HTMLButtonElement>('button[aria-label^="Подменю"]')!;
    expect(parent.getAttribute('aria-current')).toBe('location');
    expect(child.closest('[hidden]')).not.toBeNull();
    await act(async () => toggle.click());
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
    expect(child.closest('[hidden]')).toBeNull();
    await act(async () => child.click());
    expect(onNavigate).toHaveBeenCalledTimes(1);
    expect(child.getAttribute('aria-current')).toBe('page');
    expect(parent.getAttribute('aria-current')).toBeNull();
    expect(toggle.getAttribute('aria-expanded')).toBe('true');
  } finally {
    await act(async () => root.unmount());
    host.remove();
    vi.unstubAllGlobals();
  }
});
