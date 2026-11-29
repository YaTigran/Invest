import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '@fontsource-variable/inter';
import './index.css';
import App from './App';
import { AppProvider } from './lib/app';
import { ToastProvider } from './components/ui/Toast';

async function start() {
  // Dev-only mock backend: `npm run dev:mock` (VITE_MOCK=1). Never in production builds.
  if (import.meta.env.DEV && import.meta.env.VITE_MOCK === '1') {
    const { installMock } = await import('./api/mock');
    installMock();
  }
  createRoot(document.getElementById('root')!).render(
    <StrictMode>
      <ToastProvider>
        <AppProvider>
          <App />
        </AppProvider>
      </ToastProvider>
    </StrictMode>,
  );
}

start();
