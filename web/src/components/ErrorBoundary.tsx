import React from 'react';

interface Props {
  /** Changing this resets the boundary (e.g. the screen id), so moving to another screen recovers. */
  resetKey: string;
  children: React.ReactNode;
}

interface State {
  error: Error | null;
}

/** Keeps one broken screen from blanking the whole app; says what failed and how to recover. */
export class ErrorBoundary extends React.Component<Props, State> {
  state: State = { error: null };

  static getDerivedStateFromError(error: Error): State {
    return { error };
  }

  componentDidUpdate(prev: Props) {
    if (prev.resetKey !== this.props.resetKey && this.state.error) this.setState({ error: null });
  }

  componentDidCatch(error: Error, info: React.ErrorInfo) {
    console.error('Screen failed to render', error, info.componentStack);
  }

  render() {
    if (!this.state.error) return this.props.children;
    return (
      <div className="ps-empty" role="alert">
        <b>This screen hit a problem</b>
        <span>
          Nothing was changed in your jobs or transcripts. Try again, or open another screen from the menu.
        </span>
        <code style={{ fontSize: 12, opacity: 0.75, overflowWrap: 'anywhere' }}>{this.state.error.message}</code>
        <div style={{ display: 'flex', gap: 8, marginTop: 8 }}>
          <button type="button" className="btn btn-primary" onClick={() => this.setState({ error: null })}>
            Try again
          </button>
          <button type="button" className="btn btn-secondary" onClick={() => window.location.reload()}>
            Reload the app
          </button>
        </div>
      </div>
    );
  }
}
