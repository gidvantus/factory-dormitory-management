import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import '../../index.css';
import { CardsLab } from './CardsLab';

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <CardsLab />
  </StrictMode>,
);
