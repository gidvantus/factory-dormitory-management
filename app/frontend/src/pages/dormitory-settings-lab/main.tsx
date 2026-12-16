import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { SettingsLab } from './SettingsLab';
import '../../index.css';

const root = document.getElementById('root');
if (root === null) throw new Error('Не найден узел #root');

createRoot(root).render(
  <StrictMode>
    <SettingsLab />
  </StrictMode>,
);
