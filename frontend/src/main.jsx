import { useEffect, useState } from 'react'
import { createRoot } from 'react-dom/client'
import './styles.css'

const presets = [50, 100, 500, 1000]
const formatter = new Intl.NumberFormat('uk-UA', { maximumFractionDigits: 2 })
const checkoutUrl = 'https://www.liqpay.ua/api/3/checkout'

async function request(path, options) {
  let response
  try {
    response = await fetch(path, options)
  } catch (error) {
    if (error.name === 'AbortError') throw error
    throw new Error('Не вдалося з’єднатися із сервером. Спробуйте ще раз.')
  }
  const body = await response.json().catch(() => null)
  if (!response.ok || !body) {
    throw new Error(
      typeof body?.detail === 'string'
        ? body.detail
        : 'Сервер не зміг обробити запит. Спробуйте ще раз.',
    )
  }
  return body
}

function sendToCheckout(payment) {
  if (payment.checkout_url !== checkoutUrl) {
    throw new Error('Не вдалося відкрити LiqPay Checkout.')
  }

  const form = document.createElement('form')
  form.method = 'POST'
  form.action = checkoutUrl
  for (const name of ['data', 'signature']) {
    const field = document.createElement('input')
    field.type = 'hidden'
    field.name = name
    field.value = payment[name]
    form.append(field)
  }
  document.body.append(form)
  window.history.replaceState(null, '', `?order=${encodeURIComponent(payment.order_id)}`)
  form.submit()
}

function DonationForm() {
  const [amount, setAmount] = useState('100')
  const [amountError, setAmountError] = useState('')
  const [requestError, setRequestError] = useState('')
  const [submitting, setSubmitting] = useState(false)

  function changeAmount(value) {
    setAmount(value)
    setAmountError('')
    setRequestError('')
  }

  async function donate(event) {
    event.preventDefault()
    if (submitting) return

    const value = amount.trim().replace(',', '.')
    if (!/^[0-9]{1,5}(\.[0-9]{1,2})?$/.test(value) || Number(value) < 1 || Number(value) > 10000) {
      setAmountError('Введіть від 1 до 10 000 грн, до двох знаків після коми.')
      event.currentTarget.elements.amount.focus()
      return
    }

    setSubmitting(true)
    setRequestError('')
    try {
      const payment = await request('/api/payments', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ amount: value }),
      })
      sendToCheckout(payment)
    } catch (error) {
      setRequestError(error.message)
      setSubmitting(false)
    }
  }

  return (
    <section className="card" aria-labelledby="donation-title">
      <h2 id="donation-title">Сума донату</h2>
      <p className="muted card-intro">Оберіть суму для тестового платежу.</p>
      <form onSubmit={donate} noValidate aria-busy={submitting}>
        <div className="presets" role="group" aria-label="Готові суми донату">
          {presets.map((preset) => (
            <button
              key={preset}
              type="button"
              className="preset"
              disabled={submitting}
              aria-pressed={Number(amount.replace(',', '.')) === preset}
              onClick={() => changeAmount(String(preset))}
            >
              <span>{formatter.format(preset)}</span><small>грн</small>
            </button>
          ))}
        </div>
        <label htmlFor="amount">Або введіть свою суму</label>
        <div className="amount-field" data-invalid={Boolean(amountError)}>
          <input
            id="amount"
            name="amount"
            inputMode="decimal"
            autoComplete="off"
            value={amount}
            onChange={(event) => changeAmount(event.target.value)}
            disabled={submitting}
            aria-invalid={Boolean(amountError)}
            aria-describedby={amountError ? 'amount-error' : 'amount-hint'}
          />
          <span aria-hidden="true">₴</span>
        </div>
        <p id="amount-hint" className="muted hint">Від 1 до 10 000 грн</p>
        {amountError && <p id="amount-error" className="error" role="alert">{amountError}</p>}
        {requestError && <p className="error" role="alert">{requestError}</p>}
        <button className="primary" type="submit" disabled={submitting}>
          {submitting ? 'Відкриваємо LiqPay…' : 'Задонатити'}
          <span aria-hidden="true">↗</span>
        </button>
      </form>
      <p className="muted checkout-note">Оплата на сторінці LiqPay Sandbox</p>
    </section>
  )
}

const results = {
  pending: ['Очікуємо підтвердження', 'LiqPay ще не підтвердив результат тестового платежу.'],
  paid: ['Тестовий платіж успішний', 'LiqPay підтвердив тестовий платіж. Реальні кошти не списані.'],
  failed: ['Тестовий платіж не пройшов', 'LiqPay повідомив про невдалий платіж. Можна створити новий.'],
  reversed: ['Тестовий платіж повернено', 'LiqPay повідомив про повернення тестового платежу.'],
}

function PaymentResult({ orderId }) {
  const [payment, setPayment] = useState(null)
  const [error, setError] = useState('')
  const [checking, setChecking] = useState(true)
  const [refresh, setRefresh] = useState(0)
  const validOrder = /^[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}$/i.test(orderId)

  useEffect(() => {
    if (!validOrder) return

    const controller = new AbortController()
    let timer
    let attempts = 0

    async function check() {
      setChecking(true)
      setError('')
      try {
        const answer = await request(`/api/payments/${encodeURIComponent(orderId)}`, {
          signal: controller.signal,
          cache: 'no-store',
        })
        if (controller.signal.aborted) return
        setPayment(answer)
        attempts += 1
        if (answer.outcome === 'pending' && attempts < 6) {
          timer = window.setTimeout(check, 2500)
        }
      } catch (failure) {
        if (!controller.signal.aborted) setError(failure.message)
      } finally {
        if (!controller.signal.aborted) setChecking(false)
      }
    }

    check()
    return () => {
      window.clearTimeout(timer)
      controller.abort()
    }
  }, [orderId, refresh, validOrder])

  const outcome = payment?.outcome ?? 'pending'
  const [title, description] = results[outcome]

  return (
    <section className="card result-card" aria-labelledby="result-title">
      <h2 id="result-title">Результат оплати</h2>
      <div className="result-box" data-outcome={outcome} role="status">
        <strong>{payment ? title : checking && validOrder ? 'Перевіряємо платіж…' : 'Статус невідомий'}</strong>
        {payment && <p>{description}</p>}
      </div>
      {!validOrder && <p className="error" role="alert">Некоректний ідентифікатор платежу.</p>}
      {error && <p className="error" role="alert">{error}</p>}
      {payment && (
        <dl className="details">
          <div><dt>Сума</dt><dd>{formatter.format(payment.amount)} грн</dd></div>
          <div><dt>Статус</dt><dd><code>{payment.status}</code></dd></div>
          <div><dt>ID платежу</dt><dd><code>{payment.order_id}</code></dd></div>
        </dl>
      )}
      {validOrder && (
        <button className="primary" disabled={checking} onClick={() => setRefresh(refresh + 1)}>
          {checking ? 'Перевіряємо…' : 'Оновити статус'}
        </button>
      )}
      <a className="return-link" href="/">До форми донату</a>
    </section>
  )
}

function App() {
  const orderId = new URLSearchParams(window.location.search).get('order')
  return (
    <div className="shell">
      <header className="header">
        <a className="brand" href="/">
          <span className="brand-flag" aria-hidden="true" />
          Демо донатів
        </a>
        <span className="sandbox-badge"><span aria-hidden="true" />Тестовий режим</span>
      </header>

      <main className="layout">
        <div className="intro">
          <h1>Підтримай <span>ЗСУ</span></h1>
          <p>Навчальна сторінка донатів із LiqPay Sandbox.</p>
          <div className="flag-art" aria-hidden="true">
            <div className="flag-artwork" />
          </div>
        </div>
        {orderId === null ? <DonationForm /> : <PaymentResult orderId={orderId} />}
      </main>

      <aside className="sandbox-notice" aria-label="Інформація про тестовий режим">
        <span className="notice-icon" aria-hidden="true">i</span>
        <div><strong>Тільки тестові платежі</strong><p>Кошти не списуються й не переказуються.</p></div>
      </aside>

      <footer>Практична робота з дисципліни «Безпека програм та даних»</footer>
    </div>
  )
}

window.addEventListener('pageshow', (event) => {
  if (event.persisted && new URLSearchParams(window.location.search).has('order')) {
    window.location.reload()
  }
})

createRoot(document.getElementById('root')).render(<App />)
