# Changelog

## 1.3.2
- Fix: the projected bill and projected net kWh no longer scale the opening balance / opening net kWh. They are fixed carry-overs, added once; only energy tracked this cycle is projected.

## 1.3.1
- kWh target uses the same sign convention as the money target: negative = you are owed, positive = you owe.

## 1.3.0
- Last bill amount / period end and a "Set target bill to last bill" button.
- Money target is entered as a bill (negative = you are paid).
- Opening balance and opening net kWh for charges before tracking started.

## 1.2.0
- Bill cycle start date entity and opening balance.

## 1.0.0
- First release: cycle tracking, tariffs, projections, optional export control.
