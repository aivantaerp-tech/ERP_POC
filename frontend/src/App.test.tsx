import { render, screen } from '@testing-library/react';
import { describe, expect, it } from 'vitest';
import { App } from './App';

describe('App', () => {
  it('shows the login form when there is no session', async () => {
    window.history.pushState({}, '', '/gl/journals');
    render(<App />);
    expect(await screen.findByLabelText('Tenant code')).toBeInTheDocument();
    expect(screen.getByLabelText('Username')).toBeInTheDocument();
    expect(screen.getByLabelText('Password')).toBeInTheDocument();
  });
});
