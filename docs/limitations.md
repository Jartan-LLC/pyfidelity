# Limitations

What pyfidelity can't do, what to know before you trade or log in, and what had no live check.

## What it can't do

- It places market and limit orders only.
- It can't show an order's status or cancel an order. Do both at Fidelity.
- Account balances and `get_account_numbers()` come from Fidelity's list of accounts money can move
  from. `get_accounts()` adds any other account that holds a position in the positions download,
  with `None` balances; an account absent from both lists isn't returned.
- 4.0.0 removed these features, which may return in a 4.x release:
  - repricing of market orders for a stock under $1. pyfidelity refuses such an order, so use a limit
    order;
  - extended-hours orders;
  - the margin marker on a position;
  - an account's type;
  - logging out at Fidelity.

## Before you trade or log in

- Every order with `dry=False` is real: pyfidelity has no practice mode. With `dry=True`, the default,
  it stops at Fidelity's preview and places nothing.
- A login from a device Fidelity doesn't know risks its rate limit. [Rate Limiting](exceptions.md#rate-limiting)
  says how to stay a device it knows.

## What had no live check

- Fidelity serves one of two trade tickets, and which one varies by account. The segmented one, with
  buttons instead of dropdowns for the action and the order type, had no live check.
- Login with an authenticator app's code (TOTP) was tested on made-up pages only and awaits a live
  check.
- A limit price above $100,000 had no live check. If the ticket refuses or shortens one,
  `place_order()` raises before the preview and places nothing.
- Which kinds of account Fidelity leaves out of its transfer-source list, and so receive positions
  from the download with `None` balances in `get_accounts()`, had no live check.

Live checks of the order preview were unavailable for 4.0.0. These parts were tested on saved or
made-up pages only: that the preview shows the requested account, that its order details match the
request, how its numbers and fractional quantities are read, and how a fee notice is told from a
warning that stops the order. pyfidelity watches for a foreign settlement fee notice for about
3 seconds after the preview shows its Place order button; a notice that appears later isn't seen.
