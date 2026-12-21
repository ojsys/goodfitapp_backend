import { useState } from 'react';
import { Icon } from '../components/Icon';
import { Button, Card, Meter, Modal, Notice, PageHead } from '../components/ui';
import { useAccount } from '../store';
import { fmtLong, fmtShort, money, PACKAGES, PRO_EVENTS_PER_MONTH, PRO_MONTHLY, STARTER_MONTHLY } from '../lib';

export function Billing() {
  const { account, events, state, act, toast, can, owner, readOnly } = useAccount();
  const opts = state.options;
  const returnUrl = window.location.href;
  const [confirm, setConfirm] = useState<'upgrade' | 'downgrade' | null>(null);
  const invoices = state.invoices.filter((i) => i.accountId === account.id).sort((a, b) => +new Date(b.date) - +new Date(a.date));
  const canBill = can('billing');
  const used = events.filter((e) => e.kind === 'featured' && e.pkg === 'partner' && e.status !== 'draft' && new Date(e.featureStart ?? e.createdAt).getMonth() === new Date().getMonth()).length;

  if (account.kind === 'house') {
    return (
      <>
        <PageHead eyebrow={`${account.name} · Parent company`} title="Billing" />
        <Card className="success">
          <span className="icon-circle icon-circle--olive">
            <Icon name="check" size={24} stroke={2.4} />
          </span>
          <h2 className="card-display">House account, no billing</h2>
          <p className="muted">{account.name} runs A Good Fit, so this account has every Pro feature, featured events are free, and there’s nothing to pay.</p>
        </Card>
      </>
    );
  }

  const isPro = account.plan === 'Pro';

  const upgrade = async () => {
    await act('billing.upgrade', { returnUrl });
    setConfirm(null);
  };

  const downgrade = async () => {
    await act('billing.downgrade');
    setConfirm(null);
  };

  return (
    <>
      <PageHead eyebrow={account.name} title="Billing" />
      {!canBill && !readOnly && (
        <Notice>
          You can see billing, but only owners can change it. {owner ? `Ask ${owner.name.split(' ')[0]} to make changes.` : ''}
        </Notice>
      )}

      <div className="cols">
        <div className="cols__main">
          <Card
            title={isPro ? 'Partner Pro' : 'Partner Starter'}
            sub={`${money(isPro ? PRO_MONTHLY : STARTER_MONTHLY)} a month${account.renewsOn ? ` · Renews ${fmtLong(account.renewsOn)}` : account.verified ? '' : ' · Starts when you’re verified'}`}
            action={<span className="tag tag--olive">Active</span>}
          >
            {isPro ? (
              <>
                <p className="muted">
                  {used} of {PRO_EVENTS_PER_MONTH} featured events used this month. Extra events use Spotlight or Boost pricing.
                </p>
                <Meter value={used} max={PRO_EVENTS_PER_MONTH} tone="gold" />
                <ul className="ticks">
                  <li>Up to 4 featured events a month on Events, Home and the Community hub</li>
                  <li>Full results: show-up rate and cost per RSVP for every event</li>
                  <li>Team roles, so your staff can help run events</li>
                  <li>Everything in Starter: partner profile, unlimited events and basic results</li>
                </ul>
                {canBill &&
                  (account.planCancels ? (
                    <Button size="sm" onClick={upgrade}>
                      Keep Pro
                    </Button>
                  ) : (
                    <Button kind="ghost" size="sm" onClick={() => setConfirm('downgrade')}>
                      Switch to Starter
                    </Button>
                  ))}
              </>
            ) : (
              <>
                <ul className="ticks">
                  <li>Partner profile and unlimited events, including your own club</li>
                  <li>Basic results: views, taps and RSVPs</li>
                  <li>Feature events one at a time:</li>
                </ul>
                <div className="price-list">
                  {PACKAGES.filter((p) => p.id !== 'partner').map((p) => (
                    <div key={p.id} className="price-list__row">
                      <span className="row-title">{p.name}</span>
                      <span className="row-meta">
                        {p.runs} · {p.where}
                      </span>
                      <span className="num">{p.priceLabel}</span>
                    </div>
                  ))}
                </div>
                <div className="upsell">
                  <div>
                    <div className="row-title">Partner Pro · {money(PRO_MONTHLY)} a month</div>
                    <div className="row-meta">Includes {PRO_EVENTS_PER_MONTH} featured events a month on Events, Home and the Community hub, plus full results and team roles.</div>
                  </div>
                  {canBill && <Button onClick={() => setConfirm('upgrade')}>Upgrade to Pro</Button>}
                </div>
              </>
            )}
          </Card>

          <Card title="Invoices" pad={false}>
            {invoices.length ? (
              <div className="table">
                <div className="table__head grid-inv">
                  <span>Date</span>
                  <span>Description</span>
                  <span>Amount</span>
                  <span>Status</span>
                  <span />
                </div>
                {invoices.map((i) => (
                  <div className="table__row grid-inv" key={i.id}>
                    <span className="row-meta">{fmtShort(i.date)}</span>
                    <span className="row-title">{i.desc}</span>
                    <span className="num">{money(i.amount)}</span>
                    <span>
                      <span className={'tag ' + (i.status === 'Paid' ? 'tag--olive' : 'tag--gold')}>{i.status}</span>
                    </span>
                    <span className="right">
                      {i.status === 'Paid' && (
                        <button
                          type="button"
                          className="link"
                          onClick={() => (i.receipt ? window.open(i.receipt, '_blank', 'noopener') : opts.stripe && canBill ? act('billing.card', { returnUrl }) : toast('Receipts download as PDFs once online billing is switched on'))}
                        >
                          Receipt
                        </button>
                      )}
                    </span>
                  </div>
                ))}
              </div>
            ) : (
              <p className="muted card-pad">No invoices yet. You’re only charged once a featured event is approved.</p>
            )}
          </Card>
        </div>

        <div className="cols__side">
          <Card title="Payment method">
            {account.verified || invoices.length ? (
              <div className="person">
                <span className="icon-circle icon-circle--muted">
                  <Icon name="card" size={20} />
                </span>
                <span>
                  <span className="row-title">Card on file</span>
                  <span className="row-meta">Managed by our payment provider</span>
                </span>
              </div>
            ) : (
              <p className="muted">Add a card when you submit your first featured event.</p>
            )}
            {canBill && (
              <Button kind="outline" size="sm" onClick={() => (opts.stripe ? act('billing.card', { returnUrl }) : toast('Online billing isn’t switched on yet. We’ll set up payment with you.'))}>
                Update payment method
              </Button>
            )}
          </Card>
          <Card title="How billing works">
            <ul className="ticks">
              <li>Starter is {money(STARTER_MONTHLY)} a month and starts once you’re verified.</li>
              <li>Pro is {money(PRO_MONTHLY)} a month and includes {PRO_EVENTS_PER_MONTH} featured events. Extra events use Spotlight or Boost pricing.</li>
              <li>Featured events are charged only after they’re approved.</li>
              <li>Plans renew monthly. Cancel any time and keep your plan until the period ends.</li>
            </ul>
          </Card>
        </div>
      </div>

      {confirm === 'upgrade' && (
        <Modal
          title="Upgrade to Partner Pro?"
          onClose={() => setConfirm(null)}
          footer={
            <>
              <Button kind="secondary" onClick={() => setConfirm(null)}>
                Not now
              </Button>
              <Button onClick={upgrade}>Upgrade for {money(PRO_MONTHLY)} a month</Button>
            </>
          }
        >
          <p>You’ll be charged {money(PRO_MONTHLY)} today and every month after, in place of Starter. You get {PRO_EVENTS_PER_MONTH} featured events a month included, full results and team roles.</p>
          {!opts.stripe && <p className="muted small">Prototype: no card is charged.</p>}
        </Modal>
      )}
      {confirm === 'downgrade' && (
        <Modal
          title="Switch to Partner Starter?"
          onClose={() => setConfirm(null)}
          footer={
            <>
              <Button kind="secondary" onClick={() => setConfirm(null)}>
                Keep Pro
              </Button>
              <Button kind="danger" onClick={downgrade}>
                Switch
              </Button>
            </>
          }
        >
          <p>From your next renewal you’ll pay {money(STARTER_MONTHLY)} a month. Your profile, club and events stay. Featured events go back to Spotlight or Boost pricing, results go back to basic, and team members lose access.</p>
        </Modal>
      )}
    </>
  );
}
