# How RxJS Does Reactive Programming: Observables Under the Hood

*What actually happens when you call `subscribe()`: an Observable is a function, operators are functions that wrap it, and cancellation is a chain of teardown callbacks. This article builds a tiny Observable from scratch to show it.*

> Companion to [Reactive Programming with RxJS](./reactive-programming.en.md), which covers *using* RxJS (cold vs hot, the `switchMap` family, unsubscribing, deprecated idioms). This one explains *how it works*. For the Apple side of the same idea, see [Swift Combine vs RxJS](../paradigms/combine-vs-rxjs.en.md).

Reference version: **RxJS 7.8.2**. The code in this article was run on Node.js 22.

## Abbreviations

| Abbreviation | Full name |
|---|---|
| FRP | Functional Reactive Programming |
| API | Application Programming Interface |
| DOM | Document Object Model |
| HTTP | Hypertext Transfer Protocol |
| GC | Garbage Collection / Garbage Collector |
| TC39 | Technical Committee 39 (the ECMAScript standards committee) |
| WICG | Web Incubator Community Group |

---

## 1. What "reactive" means here

Reactive programming means **describing how a program reacts to values that arrive over time**, instead of writing the steps that pull or poll for them. A spreadsheet is the classic example: you declare `C1 = A1 + B1` once, and the sheet recomputes whenever an input changes.

RxJS brings that to JavaScript's asynchronous sources (events, timers, HTTP, WebSockets) with three ideas taken from the Observer and Iterator patterns plus functional programming:

| Idea | In RxJS |
|---|---|
| A **push**-based collection: values are delivered to you when they happen | `Observable<T>` |
| **Composition** with pure functions, the way arrays use `map` and `filter` | operators in `pipe()` |
| **Lifecycle** as data: a stream can end with success or failure, and can be cancelled | `complete`, `error`, `unsubscribe()` |

The table below places the Observable among the other ways JavaScript produces values:

| | Single value | Multiple values |
|---|---|---|
| **Pull** (consumer asks) | function | iterator / generator |
| **Push** (producer delivers) | Promise | **Observable** |

## 2. An Observable is just a function

The key to RxJS is that **an Observable is a function wrapped in an object**. `new Observable(fn)` stores `fn`. `subscribe(observer)` calls `fn` with an object that forwards to your observer. Nothing else happens until then:

```js
import { Observable } from 'rxjs';

const src$ = new Observable(subscriber => {
  console.log('producer started');
  subscriber.next(1);
  subscriber.next(2);
  subscriber.complete();
  subscriber.next(3);                       // ignored: the stream is already closed
  return () => console.log('teardown');     // runs on complete, error or unsubscribe
});

console.log('before subscribe');
src$.subscribe({ next: v => console.log('A', v), complete: () => console.log('A done') });
```

Output (verified):

```text
before subscribe
producer started
A 1
A 2
A done
teardown
```

Four properties follow directly from "it's a function":

1. **Lazy.** Defining `src$` runs nothing. `producer started` prints only on `subscribe`.
2. **Unicast by default ("cold").** Every `subscribe` calls the function again, so two subscribers to an HTTP Observable send two requests.
3. **Synchronous unless the producer isn't.** `next(1)` above is delivered immediately, in the same call stack. RxJS only goes asynchronous when the source is asynchronous (a timer, an event) or a scheduler makes it so (§7).
4. **The return value is the cleanup.** The function returns a teardown: clear the interval, remove the event listener, abort the fetch.

## 3. Build a tiny Observable to see the machinery

About 40 lines are enough to reproduce the core of RxJS: the observable contract, operators, `pipe`, and teardown that propagates upstream.

```js
class MiniObservable {
  constructor(producer) { this.producer = producer; }   // producer: (subscriber) => teardown

  subscribe(observer) {
    let closed = false;
    let cleanup = null;
    const teardown = () => { const c = cleanup; cleanup = null; c?.(); };

    const subscriber = {                   // enforces the Observable contract
      next(v)  { if (!closed) observer.next?.(v); },
      error(e) { if (!closed) { closed = true; observer.error?.(e); teardown(); } },
      complete() { if (!closed) { closed = true; observer.complete?.(); teardown(); } },
    };

    cleanup = this.producer(subscriber) ?? null;
    if (closed) teardown();                // source finished synchronously
    return { unsubscribe() { closed = true; teardown(); } };
  }

  pipe(...operators) { return operators.reduce((src, op) => op(src), this); }
}

// An operator: a function from source Observable to a new Observable
const map = fn => source => new MiniObservable(subscriber => {
  const inner = source.subscribe({
    next: v => subscriber.next(fn(v)),
    error: e => subscriber.error(e),
    complete: () => subscriber.complete(),
  });
  return () => inner.unsubscribe();        // unsubscribing downstream unsubscribes upstream
});

const interval = ms => new MiniObservable(subscriber => {
  let i = 0;
  const id = setInterval(() => subscriber.next(i++), ms);
  return () => { clearInterval(id); console.log('interval cleared'); };
});

const sub = interval(100).pipe(map(x => x * 10)).subscribe({ next: v => console.log('tick', v) });
setTimeout(() => sub.unsubscribe(), 350);
// tick 0, tick 10, tick 20, interval cleared
```

What this shows about the real library:

- **The contract** (`next* (error | complete)?`): after `error` or `complete`, nothing more is delivered, and teardown runs exactly once. RxJS's `Subscriber` class enforces this so producers can't break it.
- **An operator is a function from Observable to Observable.** `map(fn)` returns `source => new Observable(...)`. `pipe` simply applies those functions in order. This is why RxJS 6+ operators are standalone, tree-shakeable functions rather than prototype methods.
- **Subscribing goes up, values come down.** Subscribing to the last Observable in a pipe subscribes to its source, which subscribes to *its* source, all the way to the producer. Values then flow back down through each operator's `next`.
- **Teardown goes up too.** `unsubscribe()` at the bottom calls each operator's cleanup, which unsubscribes from the level above, until the `interval` clears its timer.

```mermaid
sequenceDiagram
    participant C as Consumer
    participant M as map operator
    participant I as interval producer
    C->>M: subscribe(observer)
    M->>I: subscribe(inner observer)
    I-->>I: setInterval
    I->>M: next(0)
    M->>C: next(0 * 10)
    I->>M: next(1)
    M->>C: next(10)
    C->>M: unsubscribe()
    M->>I: unsubscribe()
    I-->>I: clearInterval
```

## 4. The real implementation, briefly

RxJS 7 does the same thing with more care:

| Piece | Role |
|---|---|
| `Observable` | holds the subscribe function. `subscribe()` wraps your observer in a `SafeSubscriber` |
| `Subscriber` | enforces the contract (`isStopped`), forwards `next`/`error`/`complete`, and is itself a `Subscription` |
| `Subscription` | a tree of teardowns. `add()` attaches child teardowns, and `unsubscribe()` runs them all once |
| `operate()` + `createOperatorSubscriber()` | internal helpers that every operator uses to subscribe to its source and forward to the destination with a few overrides |
| unhandled errors | an `error` with no handler is rethrown asynchronously through `config.onUnhandledError` / `reportUnhandledError`, so it isn't silently swallowed |

The design rule holds everywhere: **every operator subscribes to its source, and its `Subscription` is a child of the downstream one.** Cancelling the outermost subscription walks the whole tree.

## 5. Higher-order streams: how `switchMap` cancels

Operators such as `switchMap`, `mergeMap`, `concatMap` and `exhaustMap` map each value to an **inner Observable** and subscribe to it. They differ only in what they do with inner subscriptions that are already running:

| Operator | When a new outer value arrives |
|---|---|
| `switchMap` | **unsubscribes the current inner** (its teardown runs, so an HTTP request is aborted) and subscribes to the new one |
| `mergeMap` | adds another inner subscription, all running at once (optional `concurrent` limit) |
| `concatMap` | buffers the value and subscribes only when the current inner completes |
| `exhaustMap` | ignores the value while an inner is active |

You can see the cancellation through `finalize`, which runs at teardown:

```js
import { Subject, timer } from 'rxjs';
import { map, switchMap, finalize } from 'rxjs/operators';

const clicks = new Subject();
clicks.pipe(
  switchMap(n => timer(50).pipe(
    map(() => `result ${n}`),
    finalize(() => console.log(`inner ${n} finalized`)),
  )),
).subscribe(v => console.log(v));

clicks.next(1);
clicks.next(2);                        // cancels inner 1 before its timer fires
setTimeout(() => clicks.next(3), 100);
```

```text
inner 1 finalized      <- torn down without emitting: cancelled
result 2
inner 2 finalized      <- completed normally
result 3
inner 3 finalized
```

This is what makes RxJS good at cancellation. "Cancel the previous request" isn't a flag you maintain yourself. It's the teardown chain from §3, triggered by the operator.

## 6. Subjects: from unicast to multicast

A plain Observable runs its producer once **per subscriber**. A `Subject` is both an Observable and an Observer, and it keeps **a list of observers**: calling `subject.next(v)` loops over that list. That's how one source is shared:

| Type | What new subscribers get |
|---|---|
| `Subject` | only values sent after they subscribe |
| `BehaviorSubject(initial)` | the current value right away, then updates (state) |
| `ReplaySubject(n)` | the last *n* values, then updates |
| `AsyncSubject` | only the final value, when the subject completes |

`share()` and `shareReplay()` are built on this. They subscribe to the source **once** through an internal Subject, and they reference-count subscribers so the source is torn down when the last one leaves (`share()` by default; `shareReplay` does this only with `refCount: true`).

```mermaid
flowchart LR
    subgraph Cold["Cold: one producer per subscriber"]
        P1[producer run 1] --> A1[subscriber A]
        P2[producer run 2] --> B1[subscriber B]
    end
    subgraph Hot["Hot via share(): one producer"]
        P3[producer] --> S[internal Subject]
        S --> A2[subscriber A]
        S --> B2[subscriber B]
    end
```

## 7. Time and schedulers

JavaScript is single-threaded, so RxJS has no worker threads to manage. "When" a value is delivered is decided by **schedulers**, which map onto the event loop:

| Scheduler | Runs work | Used by default for |
|---|---|---|
| none (synchronous) | immediately, same call stack | `of`, `from(array)`, most operators |
| `queueScheduler` | synchronously, but trampolined (queued) to avoid deep recursion | recursive scheduling |
| `asapScheduler` | as a **microtask**, like `Promise.then` | — |
| `asyncScheduler` | as a **macrotask** via `setTimeout` / `setInterval` | `interval`, `timer`, `debounceTime`, `delay` |
| `animationFrameScheduler` | before the next browser repaint | smooth animations |

```js
of('async').pipe(observeOn(asyncScheduler)).subscribe(console.log);
of('asap').pipe(observeOn(asapScheduler)).subscribe(console.log);
of('sync').subscribe(console.log);
Promise.resolve().then(() => console.log('promise microtask'));
// sync, asap, promise microtask, async
```

Time-based operators take an optional scheduler argument. That's also what makes them testable: `TestScheduler` replaces real time with virtual frames, and you write expectations as **marble strings** (`'-a-b-|'`) that run instantly.

## 8. Errors and back-pressure: what RxJS does and doesn't do

- **An error terminates the stream.** After `error`, the contract forbids more values, so a pipeline that should outlive a failure (a search box, a WebSocket feed) has to handle the error *inside* the inner Observable: `switchMap(q => http(q).pipe(catchError(() => of([]))))`. `retry` and `retry({ delay })` resubscribe, which re-runs the producer of a cold source.
- **There's no back-pressure protocol.** RxJS is purely push: a producer emits as fast as it likes, and a slow consumer can't ask it to slow down. You manage rate with **lossy or buffering operators** instead: `throttleTime`, `debounceTime`, `sampleTime`, `auditTime` (drop values), `bufferTime`, `bufferCount` (batch values), or `mergeMap(fn, concurrent)` / `concatMap` (limit how much inner work runs at once). This is a real difference from Reactive Streams in Java and from Swift Combine, which both carry *demand* upstream. See the [comparison](../paradigms/combine-vs-rxjs.en.md).

## 9. Where RxJS sits in 2026

| Alternative | Relation to RxJS |
|---|---|
| `async`/`await`, Promise | the right tool for a single value. Bridge with `firstValueFrom` / `lastValueFrom` and `from(promise)` |
| `AbortController` | manual cancellation for `fetch`. RxJS's `fromFetch` and teardown wrap it |
| **Signals** (Angular signals, Solid, Preact, Vue refs; a TC39 proposal at early stage) | synchronous, glitch-free **state** with automatic dependency tracking, and no notion of time. Angular now uses signals for component state and RxJS for event streams and async work, bridged by `toSignal` / `toObservable` |
| Native **Observable API** (WICG) | a built-in `Observable` with `EventTarget.when()`, shipped in Chromium 135 (April 2025). Not yet in Firefox or Safari. It's a small subset of RxJS's operator set |

RxJS remains the most complete way to compose **event streams over time** in JavaScript. Use signals for state and `async`/`await` for single results, and RxJS for the cases in between that need cancellation, combining or timing.

## 10. Conclusions

1. **An Observable is a lazy function** that pushes values to a subscriber and returns a teardown. Laziness, cold-by-default and synchronous delivery all follow from that.
2. **Operators are functions from Observable to Observable**, and `pipe` composes them. Subscribing travels up the chain, values travel down, and teardown travels up again.
3. **Cancellation is structural.** A `Subscription` tree means one `unsubscribe()` (or a `switchMap` switching to the next value) tears down every level: timers, listeners, requests.
4. **Subjects turn unicast into multicast**, and `share`/`shareReplay` package that with reference counting.
5. **Timing is the event loop, made explicit by schedulers.** RxJS has no back-pressure, so you control rate with throttling, buffering and concurrency limits.

*References: [rxjs.dev](https://rxjs.dev) (Observable, Subscription, Scheduler guides), the RxJS 7 source on [GitHub](https://github.com/ReactiveX/rxjs), [MDN: Observable API](https://developer.mozilla.org/en-US/docs/Web/API/Observable_API) and [EventTarget.when()](https://developer.mozilla.org/docs/Web/API/EventTarget/when).*
