import { useState } from 'react';
import { Header } from './components/Header';
import { CreateAccountDialog } from './features/accounts/AccountDialogs';
import { AccountsPage } from './features/accounts/AccountsPage';
import { Dashboard } from './features/dashboard/Dashboard';
import { OperationDialog } from './features/operations/OperationDialog';
import { OperationsPage } from './features/operations/OperationsPage';
import { ProfitPage } from './features/profit/ProfitPage';
import { RatesPage } from './features/rates/RatesPage';
import { useHashRoute } from './lib/useHashRoute';

export default function App() {
  const [route, go] = useHashRoute();
  const [opsFilter, setOpsFilter] = useState('');

  return (
    <div className="app-glow min-h-screen">
      <Header route={route} go={go} />
      <main key={route} className="mx-auto max-w-[1240px] animate-fade-in px-8 pb-20 pt-8">
        {route === 'dashboard' && <Dashboard />}
        {route === 'profit' && <ProfitPage />}
        {route === 'accounts' && (
          <AccountsPage
            onOpenOperations={(id) => {
              setOpsFilter(id);
              go('operations');
            }}
          />
        )}
        {route === 'operations' && <OperationsPage filter={opsFilter} setFilter={setOpsFilter} />}
        {route === 'rates' && <RatesPage />}
      </main>
      <CreateAccountDialog />
      <OperationDialog />
    </div>
  );
}
