import { Sidebar } from './components/Sidebar';
import { Empty, LinkButton } from './components/ui';
import { Icon } from './components/Icon';
import { useStore } from './store';
import { go, match, useRoute } from './router';
import { Login, Signup } from './pages/Auth';
import { Overview } from './pages/Overview';
import { EventDetail, Events } from './pages/Events';
import { Feature } from './pages/Feature';
import { ClubEventForm, ClubPage } from './pages/Club';
import { Suggestions } from './pages/Suggestions';
import { Team } from './pages/Team';
import { Billing } from './pages/Billing';
import { Settings } from './pages/Settings';
import { PartnerDetail, Partners } from './pages/Partners';
import { Analytics } from './pages/Analytics';
import { Discontinued } from './pages/Auth';

function Page({ path }: { path: string }) {
  const [p, qs] = path.split('?');
  const query = new URLSearchParams(qs ?? '');
  let m;
  if (p === '/overview') return <Overview />;
  if (p === '/events') return <Events query={query} />;
  if ((m = match('/events/:id', p))) return <EventDetail id={m.id} />;
  if (p === '/feature') return <Feature />;
  if ((m = match('/feature/:id', p))) return <Feature id={m.id} />;
  if (p === '/club') return <ClubPage />;
  if (p === '/club/new') return <ClubEventForm />;
  if ((m = match('/club/edit/:id', p))) return <ClubEventForm id={m.id} />;
  if (p === '/partners') return <Partners />;
  if (p === '/analytics') return <Analytics query={query} />;
  if ((m = match('/partners/:id', p))) return <PartnerDetail id={m.id} />;
  if (p === '/suggestions') return <Suggestions />;
  if (p === '/team') return <Team />;
  if (p === '/billing') return <Billing />;
  if (p === '/settings') return <Settings />;
  return (
    <Empty icon="overview" title="Page not found" action={<LinkButton href="#/overview">Go to Overview</LinkButton>}>
      That link doesn’t go anywhere in the portal.
    </Empty>
  );
}

export function App() {
  const path = useRoute();
  const { state, toasts, act, offline } = useStore();

  if (!state) {
    return (
      <div className="boot" role="status">
        {offline ? 'Couldn’t reach A Good Fit. Check your connection and reload.' : 'Loading…'}
      </div>
    );
  }

  const current = state.accounts.find((a) => a.id === state.accountId);
  const viewing = current?.kind === 'house' && state.viewAs ? state.accounts.find((a) => a.id === state.viewAs) : undefined;

  let body;
  if (path === '/signup' && !state.signedIn) body = <Signup />;
  else if (!state.signedIn || !current) body = <Login />;
  else if (current.status === 'offboarded') body = <Discontinued />;
  else
    body = (
      <div className="shell">
        <Sidebar path={path} />
        <main className="main" key={(viewing?.id ?? state.accountId) + path.split('?')[0]}>
          {viewing && (
            <div className="viewas" role="status">
              <Icon name="eye" size={18} />
              <span className="grow">
                Viewing <b>{viewing.name}</b> as GoodCo. Read-only, and logged in their activity.
              </span>
              <button
                type="button"
                className="viewas__exit"
                onClick={async () => {
                  await act('viewas.exit', {}, { quiet: true });
                  go(`/partners/${viewing.id}`);
                }}
              >
                Exit
              </button>
            </div>
          )}
          <div className="main__inner">
            <Page path={path === '/login' || path === '/signup' ? '/overview' : path} />
          </div>
        </main>
      </div>
    );

  return (
    <>
      {body}
      <div className="toasts" role="status" aria-live="polite">
        {toasts.map((t) => (
          <div className="toast" key={t.id}>
            <Icon name="check" size={16} color="#A8D5BF" stroke={2.4} />
            {t.text}
          </div>
        ))}
      </div>
    </>
  );
}
