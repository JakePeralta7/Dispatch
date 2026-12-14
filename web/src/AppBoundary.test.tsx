import { render, screen } from '@testing-library/react';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import App from './App';

// The root boundary lives in App.tsx around the router; making the
// router itself throw proves the fallback renders instead of a blank
// screen when the whole tree above the pages fails.
vi.mock('./router', () => ({
  AppRoutes: () => {
    throw new Error('router exploded');
  },
}));

describe('App root ErrorBoundary', () => {
  beforeEach(() => {
    vi.spyOn(console, 'error').mockImplementation(() => {});
  });

  afterEach(() => {
    vi.restoreAllMocks();
  });

  it('renders the shared fallback when the routed tree crashes', async () => {
    render(<App />);

    expect(await screen.findByText(/load this page/i)).toBeInTheDocument();
    expect(screen.getByRole('button', { name: /try again/i })).toBeInTheDocument();
  });
});
