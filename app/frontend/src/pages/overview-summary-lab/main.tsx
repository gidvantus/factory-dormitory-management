import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../../index.css';
import { OverviewSummaryLab } from './OverviewSummaryLab';

const root = document.getElementById('root');
if (!root) throw new Error('Не найден узел #root');

createRoot(root).render(
  <StrictMode>
    <OverviewSummaryLab />
  </StrictMode>,
);
