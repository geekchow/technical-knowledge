# Swift Combine vs RxJS: One Idea, Two Runtimes

*Both libraries model asynchronous work as a stream of values you transform with operators. Where they differ (typed errors, back-pressure, memory management, threads vs an event loop) comes from the language and runtime underneath each.*

> Background articles: [Swift Combine](../../mobile/ios/combine-framework.en.md), [Reactive Programming with RxJS](../javascript/reactive-programming.en.md) and [How RxJS Does Reactive Programming](../javascript/rxjs-under-the-hood.en.md).

Versions compared: **Combine** as shipped with iOS 17/18 and macOS 14/15 (the API has barely changed since 2019), and **RxJS 7.8**.

## Abbreviations

| Abbreviation | Full name |
|---|---|
| API | Application Programming Interface |
| ARC | Automatic Reference Counting |
| GC | Garbage Collection / Garbage Collector |
| GCD | Grand Central Dispatch |
| UI | User Interface |
| HTTP | Hypertext Transfer Protocol |
| FRP | Functional Reactive Programming |
| WICG | Web Incubator Community Group |

---

## 1. Same family, different homes

Both libraries descend from Microsoft's Reactive Extensions (Rx.NET, 2009): **Observable + Observer + operators + scheduler**. RxJS is the JavaScript port of that model. Combine is Apple's own version, inspired by Rx and designed to fit Swift's type system and the Reactive Streams protocol, which adds back-pressure.

| | **Swift Combine** | **RxJS** |
|---|---|---|
| Owner | Apple, closed source, part of the OS | ReactiveX community, open source (Apache 2.0) |
| Platforms | Apple platforms only (iOS 13+, macOS 10.15+) | any JavaScript runtime: browser, Node.js, Deno, Bun |
| Released | 2019 (WWDC) | 2015 (v5 rewrite); v7 is current |
| Main framework integration | SwiftUI (`ObservableObject`, `@Published`), Foundation publishers | Angular (HTTP, router, forms), NgRx, Redux-Observable |
| Momentum in 2026 | stable, few new APIs; Apple's new APIs favor async/await and Observation | stable v7; v8 prereleases; Angular adds signals alongside it |

## 2. Concept mapping

```mermaid
flowchart LR
    subgraph C["Swift Combine"]
        CP["Publisher&lt;Output, Failure&gt;"] --> CO[operators] --> CS["Subscriber<br/>sink / assign"]
        CS -.-> CC[AnyCancellable]
    end
    subgraph R["RxJS"]
        RP["Observable&lt;T&gt;"] --> RO["pipe(operators)"] --> RS["Observer<br/>subscribe"]
        RS -.-> RC[Subscription]
    end
    CP <-.same role.-> RP
    CC <-.same role.-> RC
```

| Concept | Combine | RxJS |
|---|---|---|
| Stream type | `Publisher` (protocol, `Output` + `Failure` generics) | `Observable<T>` (class) |
| Consumer | `Subscriber` (`receive(subscription:)`, `receive(_:)`, `receive(completion:)`) | `Observer` (`next`, `error`, `complete`) |
| Handle | `AnyCancellable` (cancels on `deinit`) | `Subscription` (`unsubscribe()`) |
| Terminal events | `.finished`, `.failure(Failure)` | `complete()`, `error(err)` |
| Start consuming | `sink`, `assign(to:)` | `subscribe` |
| Imperative bridge (no replay) | `PassthroughSubject` | `Subject` |
| Current-value bridge | `CurrentValueSubject` | `BehaviorSubject` |
| Replay last *n* | none built in | `ReplaySubject`, `shareReplay` |
| Type erasure | `eraseToAnyPublisher()` (needed at API boundaries) | not needed (structural typing) |
| Lazy creation | `Deferred { }` | `defer(() => …)` |
| One-shot async | `Future` (**eager**) | `from(promise)` (eager); `defer(() => fetch(...))` (lazy) |
| Property as a stream | `@Published` → `$prop` | `BehaviorSubject`, or Angular `toObservable(signal)` |

## 3. Operator translation table

| Purpose | Combine | RxJS |
|---|---|---|
| transform | `map`, `compactMap`, `tryMap` | `map`, `filter(x => x != null)` |
| filter | `filter`, `removeDuplicates` | `filter`, `distinctUntilChanged` |
| side effects | `handleEvents(receiveOutput:)`, `print()` | `tap` |
| accumulate | `scan`, `reduce`, `collect()` | `scan`, `reduce`, `toArray()` |
| first *n* / until | `prefix(n)`, `prefix(untilOutputFrom:)`, `first()` | `take(n)`, `takeUntil(o$)`, `first()` |
| quiet period | `debounce(for:scheduler:)` | `debounceTime(ms)` |
| rate limit | `throttle(for:scheduler:latest:)` | `throttleTime`, `auditTime`, `sampleTime` |
| latest of each | `combineLatest` | `combineLatest` / `combineLatestWith` |
| interleave | `merge` | `merge` / `mergeWith` |
| pairwise lockstep | `zip` | `zip` |
| wait for all to finish | `Publishers.Zip` + completion, or `collect` | `forkJoin` |
| **switch to latest inner** | `map { … }.switchToLatest()` | `switchMap` |
| **concurrent inner** | `flatMap(maxPublishers:)` | `mergeMap(fn, concurrent)` |
| **sequential inner** | `flatMap(maxPublishers: .max(1))` | `concatMap` |
| **ignore while busy** | none built in | `exhaustMap` |
| errors | `mapError`, `catch`, `replaceError(with:)`, `retry(n)` | `catchError`, `retry({ count, delay })` |
| multicast | `share()`, `multicast(subject:)` + `autoconnect()` | `share()`, `shareReplay(n)` |
| threading | `receive(on:)`, `subscribe(on:)` | `observeOn`, `subscribeOn` |
| timers | `Timer.publish(every:on:in:).autoconnect()` | `interval`, `timer` |
| events | `NotificationCenter.publisher(for:)`, KVO `publisher(for:)` | `fromEvent(target, 'click')` |
| HTTP | `URLSession.dataTaskPublisher(for:)` | `ajax`, `fromFetch`, Angular `HttpClient` |

**RxJS has many more operators** (100+, including `exhaustMap`, `windowTime`, `groupBy`, `partition`, `expand`). Combine covers the core set. You write the rest as custom operators, or use community packages such as CombineExt.

## 4. Where they really differ

### 4.1 Typed errors

```swift
// Combine: the failure type is part of the stream's type
let p: AnyPublisher<[Repo], APIError>
```

```ts
// RxJS: errors are untyped (`any` / `unknown`)
const o: Observable<Repo[]>;
```

In Combine the compiler tracks whether a stream can fail. `Never` means it can't, and APIs such as `assign(to:)` require that. Mixing failure types forces an explicit `mapError`, and that's where most "generic parameter could not be inferred" compile errors come from. RxJS leaves error types to you, which is more flexible and less safe.

### 4.2 Back-pressure: demand vs pure push

Combine adopts the **Reactive Streams** demand model. A `Subscriber` tells its `Subscription` how many values it wants (`Subscribers.Demand`: `.max(n)` or `.unlimited`), and a well-behaved publisher never sends more than that.

```swift
final class SlowSubscriber: Subscriber {
    typealias Input = Int; typealias Failure = Never
    var subscription: Subscription?
    func receive(subscription: Subscription) { self.subscription = subscription; subscription.request(.max(1)) }
    func receive(_ input: Int) -> Subscribers.Demand { print(input); return .max(1) }  // one more, please
    func receive(completion: Subscribers.Completion<Never>) {}
}
```

In practice `sink` and `assign` request `.unlimited`, so most app code never sees demand. It matters when you write custom publishers and subscribers, and for operators such as `flatMap(maxPublishers:)` and `buffer(size:prefetch:whenFull:)`.

**RxJS has no demand channel.** Producers push as fast as they like, and you control rate downstream with lossy operators (`throttleTime`, `sampleTime`, `debounceTime`), batching (`bufferTime`, `bufferCount`) or concurrency limits (`mergeMap(fn, n)`, `concatMap`).

### 4.3 Memory management decides how you unsubscribe

| | Combine (ARC) | RxJS (garbage collector) |
|---|---|---|
| Cancel when the handle goes away | **yes**: `AnyCancellable` calls `cancel()` on `deinit` | **no**: GC never unsubscribes. An active timer or listener keeps the subscription alive |
| Typical lifetime tool | `Set<AnyCancellable>` property on the owner, `assign(to: &$prop)` | `takeUntil(destroy$)`, Angular `async` pipe, `takeUntilDestroyed()` |
| Classic leak | retain cycle: `sink { self.… }` while `self` owns the cancellable → use `[weak self]` | forgotten `unsubscribe()` on a never-completing stream: a component is destroyed but its `interval` keeps running |
| Classic "nothing happens" bug | cancellable discarded right away, so the subscription dies instantly | forgot to `subscribe()` at all (cold Observable) |

The two common bugs are opposites: **Combine subscriptions die too early, RxJS subscriptions live too long.**

### 4.4 Threads vs an event loop

- **Combine runs on real threads.** `URLSession` publishers deliver on background queues, so you must `receive(on: DispatchQueue.main)` before touching UI. Time operators **require** an explicit scheduler argument (`debounce(for: .milliseconds(300), scheduler: DispatchQueue.main)`). Thread safety of shared state is your job.
- **RxJS runs on one thread.** There's no "wrong thread" for UI. Schedulers only decide *when* a callback runs (synchronously, microtask, macrotask or animation frame). Time operators default to `asyncScheduler`.

### 4.5 Hot, cold, sharing and replay

Both are mostly **cold**: `dataTaskPublisher` and `HttpClient.get` each run once per subscriber. Both offer `share()` to multicast. RxJS adds `shareReplay(1)` for "fetch once, cache for late subscribers". Combine has no built-in equivalent, so you use a `CurrentValueSubject`, `multicast(subject:)`, or a small custom operator.

### 4.6 Eager Future vs lazy defer

Combine's `Future` runs its closure **when it's created** and caches the result, much like a JavaScript `Promise`. Wrap it in `Deferred` to get lazy, per-subscriber behavior, the same reason RxJS code prefers `defer(() => fetch(url))` over `from(fetch(url))`.

## 5. The same feature in both: search-as-you-type

```swift
// Combine (inside an ObservableObject)
$query
    .debounce(for: .milliseconds(300), scheduler: DispatchQueue.main)
    .removeDuplicates()
    .filter { $0.count >= 3 }
    .map { q in
        api.search(q)                                  // AnyPublisher<[Repo], Error>
            .catch { _ in Just([]) }                   // handle errors inside
    }
    .switchToLatest()                                  // cancel the stale request
    .receive(on: DispatchQueue.main)
    .assign(to: &$results)                             // lifetime tied to the property
```

```ts
// RxJS (inside an Angular component)
this.query$.pipe(
  debounceTime(300),
  distinctUntilChanged(),
  filter(q => q.length >= 3),
  switchMap(q => this.api.search(q).pipe(
    catchError(() => of([])),                          // handle errors inside
  )),                                                  // switchMap cancels the stale request
  takeUntilDestroyed(this.destroyRef),                 // explicit lifetime
).subscribe(results => this.results.set(results));
```

Line by line the pipelines are nearly the same. The differences are the ones described in §4: an explicit **scheduler** and **main-thread hop** in Swift, **`switchMap` = `map` + `switchToLatest`**, and an explicit **lifetime operator** in RxJS where Swift relies on ARC.

## 6. Successors and neighbors

| | Apple / Swift | JavaScript |
|---|---|---|
| single async value | `async`/`await` | `async`/`await`, Promise |
| async streams | `AsyncSequence`, `AsyncStream`, swift-async-algorithms (`debounce`, `merge`, `combineLatest`) | async iterators, Node.js streams |
| UI state | **Observation** (`@Observable`, iOS 17+) | **Signals** (Angular, Solid, Vue refs; TC39 proposal) |
| bridging | `publisher.values` → `AsyncSequence` | `firstValueFrom`, `toSignal` / `toObservable` |
| native platform Observable | — | WICG `Observable` + `EventTarget.when()` (Chromium 135+) |

The trend is the same on both platforms. **State** moves to fine-grained observation (Observation, signals), **single results** move to async/await, and Rx-style streams stay for what they're best at: **time-based composition of event streams**.

## 7. Choosing, and moving between them

- **Apple app, iOS 17+, new code:** Observation for state, async/await for requests, Combine (or swift-async-algorithms) only where you need debounce, throttle, combineLatest or switch-to-latest.
- **Apple app supporting iOS 13–16:** Combine with `ObservableObject` is still the standard approach.
- **Angular:** RxJS for HTTP, routing and event streams, signals for template state.
- **Other JavaScript:** add RxJS when you have several asynchronous sources to combine, cancellation or timing rules. Otherwise use async/await.
- **Moving a developer from one to the other:** the operator table (§3) covers 90% of it. The remaining 10% are the §4 differences: typed failures and `eraseToAnyPublisher`, schedulers and threads, and opposite lifetime bugs.

## 8. Conclusions

1. **Same model**, inherited from Rx: lazy, mostly cold streams of values, transformed by composable operators, ending in completion or error, with cancellation built in.
2. **Combine is typed and pull-aware:** the failure type is in the signature, and Reactive Streams demand provides back-pressure. **RxJS is untyped and pure push**, with a much larger operator library.
3. **The runtime decides lifecycle:** under ARC a dropped `AnyCancellable` cancels at once, while under GC an RxJS subscription lives until you unsubscribe. Their typical bugs are opposite.
4. **Threads vs the event loop:** Combine needs explicit schedulers and main-thread delivery, while RxJS schedulers only order callbacks on one thread.
5. **Both are being joined by finer-grained tools** (Observation and signals for state, async/await for single values), and both remain the strongest option for composing event streams over time.

*References: Apple [Combine documentation](https://developer.apple.com/documentation/combine) (Publisher, Subscriber, Subscribers.Demand), [rxjs.dev](https://rxjs.dev), the [Reactive Streams specification](https://www.reactive-streams.org), and [MDN: Observable API](https://developer.mozilla.org/en-US/docs/Web/API/Observable_API).*
