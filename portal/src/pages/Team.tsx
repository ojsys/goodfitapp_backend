import { useEffect, useState } from 'react';
import { Icon } from '../components/Icon';
import { Avatar, Badge, Button, Card, Checkbox, Field, Modal, Notice, PageHead } from '../components/ui';
import { useAccount } from '../store';
import { colorFor, EDITABLE_ROLES, fmtAgo, initialsOf, PERM_ROWS } from '../lib';
import type { EditableRole, Role, TeamMember } from '../types';

interface Person {
  id: number;
  name: string;
  line: string;
}

export function Team() {
  const { account, team, me, state, act, toast, can, readOnly } = useAccount();
  const [invite, setInvite] = useState(false);
  const [removing, setRemoving] = useState<TeamMember | null>(null);
  const isOwner = !readOnly && me?.role === 'Owner';
  const starter = account.plan === 'Starter';
  const canManage = can('team') && !starter;
  const grid = state.perms[account.id];
  const activity = state.activity.filter((a) => a.accountId === account.id).slice(0, 8);

  const setRole = async (t: TeamMember, role: Role) => {
    const r = await act('team.role', { id: t.id, role }, { quiet: true });
    if (r.ok) toast(`${t.name.split(' ')[0]} is now ${role === 'Admin' || role === 'Organizer' ? 'an' : 'a'} ${role.toLowerCase()}`);
  };

  const flip = (perm: (typeof PERM_ROWS)[number]['id'], role: EditableRole) => act('team.grid', { perm, role, on: !grid[perm][role] }, { quiet: true });

  const remove = async () => {
    if (!removing) return;
    const t = removing;
    const r = await act('team.remove', { id: t.id }, { quiet: true });
    if (r.ok) toast(t.pending ? 'Invite canceled' : `${t.name.split(' ')[0]} was removed`);
    setRemoving(null);
  };

  return (
    <>
      <PageHead
        eyebrow={account.kind === 'house' ? `${account.name} · Parent company` : account.name}
        title="Team"
        action={
          canManage && (
            <Button kind="outline" icon="plus" onClick={() => setInvite(true)}>
              Add someone
            </Button>
          )
        }
      />
      {starter && (
        <Notice>
          Team roles are part of Partner Pro. On Starter, only the owner signs in. <a className="link" href="#/billing">See Pro</a>
        </Notice>
      )}
      {!starter && !canManage && !readOnly && <Notice>Your role can see the team but can’t change it. Owners and admins manage the team.</Notice>}

      <div className="cols">
        <div className="cols__main">
          <Card title="People" sub={`Members who can act for ${account.kind === 'house' ? 'the club' : account.name}`} pad={false}>
            <div className="table">
              <div className="table__head grid-team">
                <span>Name</span>
                <span>Role</span>
                <span />
              </div>
              {team.map((t) => {
                const self = t.id === me?.id;
                const editable = canManage && t.role !== 'Owner' && !self;
                return (
                  <div className="table__row grid-team" key={t.id}>
                    <span className="person">
                      <Avatar initials={t.initials} color={t.color} size={40} />
                      <span>
                        <span className="row-title">
                          {t.name}
                          {self && <span className="muted"> (you)</span>}
                          {t.pending && (
                            <Badge tone="gold">
                              Invite pending
                            </Badge>
                          )}
                        </span>
                        <span className="row-meta">{t.sub}</span>
                      </span>
                    </span>
                    <span>
                      {editable ? (
                        <select aria-label={`Role for ${t.name}`} className="input input--sm" value={t.role} onChange={(e) => setRole(t, e.target.value as Role)}>
                          {EDITABLE_ROLES.map((r) => (
                            <option key={r}>{r}</option>
                          ))}
                        </select>
                      ) : (
                        <span className={'tag ' + (t.role === 'Owner' ? 'tag--olive' : 'tag--muted')}>{t.role}</span>
                      )}
                    </span>
                    <span className="right">
                      {editable && (
                        <button type="button" className="link" onClick={() => setRemoving(t)}>
                          {t.pending ? 'Cancel invite' : 'Remove'}
                        </button>
                      )}
                    </span>
                  </div>
                );
              })}
            </div>
          </Card>

          <Card title="What each role can do" sub={isOwner ? 'Owners can do everything. Changes apply right away.' : 'Owners can do everything. Only owners can change this grid.'} pad={false}>
            <div className="perm">
              <div className="perm__row perm__row--head">
                <span>Permission</span>
                <span>Owner</span>
                {EDITABLE_ROLES.map((r) => (
                  <span key={r}>{r}</span>
                ))}
              </div>
              {PERM_ROWS.map((p, i) => (
                <div key={p.id}>
                  {i === 2 && (
                    <div className="perm__row perm__row--all">
                      <span className="row-title">Run assigned rides</span>
                      <span className="perm__span">All roles: attendance, ride chat, day-of updates</span>
                    </div>
                  )}
                  <div className="perm__row">
                    <span className="row-title">{p.label}</span>
                    <span className="perm__cell">
                      <Icon name="lock" size={16} color="var(--ink-muted)" />
                      <span className="sr-only">Always on for owners</span>
                    </span>
                    {EDITABLE_ROLES.map((r) => (
                      <span className="perm__cell" key={r}>
                        <Checkbox on={grid[p.id][r]} disabled={!isOwner} onChange={() => flip(p.id, r)} label={`${r}: ${p.label}`} />
                      </span>
                    ))}
                  </div>
                </div>
              ))}
            </div>
          </Card>
        </div>

        <div className="cols__side">
          <Card title="Activity">
            {activity.length ? (
              <ul className="feed">
                {activity.map((a) => (
                  <li key={a.id}>
                    <Avatar initials={a.initials} color={a.color} size={32} />
                    <span>
                      <span>
                        <b>{a.who}</b> {a.text}
                      </span>
                      <span className="row-meta">{fmtAgo(a.at)}</span>
                    </span>
                  </li>
                ))}
              </ul>
            ) : (
              <p className="muted">Team actions show up here.</p>
            )}
          </Card>
        </div>
      </div>

      {invite && (
        <InviteModal
          onClose={() => setInvite(false)}
          onSend={async (person, role) => {
            const r = await act('team.invite', { userId: person.id, role });
            if (r.ok) setInvite(false);
          }}
        />
      )}

      {removing && (
        <Modal
          title={removing.pending ? `Cancel the invite for ${removing.name}?` : `Remove ${removing.name}?`}
          onClose={() => setRemoving(null)}
          footer={
            <>
              <Button kind="secondary" onClick={() => setRemoving(null)}>
                Keep
              </Button>
              <Button kind="danger" onClick={remove}>
                {removing.pending ? 'Cancel invite' : 'Remove'}
              </Button>
            </>
          }
        >
          <p>
            {removing.pending
              ? 'The invite in their app will disappear.'
              : `${removing.name.split(' ')[0]} stays a member of the club but can’t act for it anymore. Rides they’re leading keep them as ride leader until you change it.`}
          </p>
        </Modal>
      )}
    </>
  );
}

function InviteModal({ onClose, onSend }: { onClose: () => void; onSend: (person: Person, role: EditableRole) => void }) {
  const { call } = useAccount();
  const [q, setQ] = useState('');
  const [pick, setPick] = useState<Person | null>(null);
  const [role, setRole] = useState<EditableRole>('Ride leader');
  const [results, setResults] = useState<Person[]>([]);
  const [searched, setSearched] = useState(false);

  // Searches app members by name (at least 2 letters). Only names and neighborhood come back.
  useEffect(() => {
    const term = q.trim();
    if (term.length < 2) {
      setResults([]);
      setSearched(false);
      return;
    }
    const t = setTimeout(async () => {
      const r = await call(`people/?q=${encodeURIComponent(term)}`);
      setResults(Array.isArray(r.people) ? (r.people as Person[]) : []);
      setSearched(true);
    }, 250);
    return () => clearTimeout(t);
  }, [q, call]);

  return (
    <Modal
      title="Add someone to the team"
      onClose={onClose}
      footer={
        <>
          <Button kind="secondary" onClick={onClose}>
            Cancel
          </Button>
          <Button disabled={!pick} onClick={() => pick && onSend(pick, role)}>
            Send invite
          </Button>
        </>
      }
    >
      <div className="form">
        <Field label="Find a member" hint="They need an A Good Fit account. The invite shows up in their app.">
          {(id) => (
            <input
              id={id}
              className="input"
              placeholder="Search by name"
              autoFocus
              value={q}
              onChange={(e) => {
                setQ(e.target.value);
                setPick(null);
              }}
            />
          )}
        </Field>
        <div className="pick-list" role="listbox" aria-label="Members">
          {results.map((p) => (
            <button key={p.id} type="button" role="option" aria-selected={pick?.id === p.id} className={'pick' + (pick?.id === p.id ? ' pick--on' : '')} onClick={() => setPick(p)}>
              <Avatar initials={initialsOf(p.name)} color={colorFor(p.name)} size={32} />
              <span className="grow">
                <span className="row-title">{p.name}</span>
                {p.line && <span className="row-meta">{p.line}</span>}
              </span>
              {pick?.id === p.id && <Icon name="check" size={18} color="var(--olive)" stroke={2.4} />}
            </button>
          ))}
          {searched && results.length === 0 && <p className="muted small">No members match “{q}”.</p>}
          {!searched && <p className="muted small">Type at least 2 letters of their name.</p>}
        </div>
        <Field label="Role">
          {(id) => (
            <select id={id} className="input" value={role} onChange={(e) => setRole(e.target.value as EditableRole)}>
              {EDITABLE_ROLES.map((r) => (
                <option key={r}>{r}</option>
              ))}
            </select>
          )}
        </Field>
      </div>
    </Modal>
  );
}
