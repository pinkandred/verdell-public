import React from 'react';
import { VerdellShell } from './components/product/VerdellShell';
import { PresentationProvider } from './services/presentation';

export const App: React.FC = () => {
  return (
    <PresentationProvider>
      <VerdellShell />
    </PresentationProvider>
  );
};

export default App;
