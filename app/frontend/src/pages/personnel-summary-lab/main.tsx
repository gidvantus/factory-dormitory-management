import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../../index.css';
import { PersonnelSummaryLab } from './PersonnelSummaryLab';

const root = document.getElementById('root');
if (!root) throw new Error('Не найден узел #root');

createRoot(root).render(
  <StrictMode>
    <PersonnelSummaryLab />
  </StrictMode>,
);
