import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { ResidentsDateLab } from './ResidentsDateLab';
import '../../index.css';

const root = document.getElementById('root');
if (!root) throw new Error('Не найден узел #root');

createRoot(root).render(
  <StrictMode>
    <ResidentsDateLab />
  </StrictMode>,
);
