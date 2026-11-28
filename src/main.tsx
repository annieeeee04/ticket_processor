import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import App from './App';
import { loadRadarData } from './api';
import './styles.css';

const root = createRoot(document.getElementById('root')!);
root.render(<p className="loading">Loading the radar…</p>);

loadRadarData().then(({ data, origin }) => {
  root.render(
    <StrictMode>
      <App initial={data} origin={origin} />
    </StrictMode>,
  );
});
