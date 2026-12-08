# ComplaintEsc dashboard

The supervisor dashboard for ComplaintEsc, written in React with Vite and plain CSS.

```bash
npm install
npm run dev      # http://localhost:5173
npm run build    # writes dist/
npm run lint
```

The dev server forwards `/api` and `/ws` to the FastAPI backend on port 8000.
Set `API_URL` to use another address, for example `API_URL=http://localhost:8001 npm run dev`.

## Where things are
- `src/App.jsx` has the menu and the routes.
- `src/live.jsx` opens one WebSocket per tab and shares tickets, the alert threshold and the alert count with every screen.
- `src/ui.jsx` has the shared pieces: the risk figure, the ▲ or ▼ move, the risk line and time formatting.
- `src/pages/` has one file per screen: `LiveTable`, `Conversation`, `Alerts`, `Trends` and `Settings`.
- `src/styles.css` has every style and the design tokens.
