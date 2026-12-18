import Std

/-!
Turn-one lazy updates for a fixed dictionary, with unrestricted play.
Natural numbers name words and feedback patterns. Correct guesses end the
game; the feedback function for all other guesses is arbitrary. A strategy
after the opener is a family of independent trees indexed by feedback.
All answer words are legal guesses. Scores are unnormalised integers.
-/
namespace LazyBounds
abbrev Feedback := Nat → Nat → Nat
inductive Tree where
  | stop
  | ask (word : Nat) (next : Nat → Tree)

variable (fb : Feedback)

def steps : Tree → Nat → Nat
  | .stop, _ => 0
  | .ask g next, w => if w = g then 1 else steps (next (fb g w)) w + 1

def wins : Tree → Nat → Prop
  | .stop, _ => False
  | .ask g next, w => if w = g then True else wins (next (fb g w)) w

def solves (t : Tree) (xs : List Nat) := ∀ w ∈ xs, wins fb t w

theorem positive {t : Tree} {w : Nat} (h : wins fb t w) : 1 ≤ steps fb t w := by
  cases t with
  | stop => simp [wins] at h
  | ask g next => simp only [steps]; split <;> omega

-- Guess the extra word at every previously missing branch.
def insertWord (x : Nat) : Tree → Tree
  | .stop => .ask x (fun _ => .stop)
  | .ask g next => .ask g (fun p => insertWord x (next p))

theorem insert_new (x : Nat) (t : Tree) :
    wins fb (insertWord x t) x ∧ steps fb (insertWord x t) x ≤ steps fb t x + 1 := by
  induction t with
  | stop => simp [wins, steps, insertWord]
  | ask g next ih =>
    by_cases e : x = g
    · simp [insertWord, wins, steps, e]
    · simp only [insertWord, wins, steps, if_neg e]
      exact ⟨(ih (fb g x)).1, Nat.add_le_add_right (ih (fb g x)).2 1⟩

theorem insert_old (x w : Nat) (t : Tree) (h : wins fb t w) :
    wins fb (insertWord x t) w ∧ steps fb (insertWord x t) w = steps fb t w := by
  induction t with
  | stop => simp [wins] at h
  | ask g next ih =>
    by_cases e : w = g
    · simp [insertWord, wins, steps, e]
    · simp only [insertWord, wins, steps, if_neg e] at h ⊢
      exact ⟨(ih (fb g w) h).1, congrArg Nat.succ (ih (fb g w) h).2⟩

theorem insert_height (x w : Nat) (t : Tree) :
    steps fb (insertWord x t) w ≤ steps fb t w + 1 := by
  induction t with
  | stop => simp only [insertWord, steps]; split <;> simp [steps]
  | ask g next ih =>
    simp only [insertWord, steps]
    split
    · omega
    · exact Nat.add_le_add_right (ih (fb g w)) 1

def total {α : Type} (f : α → Nat) : List α → Nat
  | [] => 0
  | x :: xs => f x + total f xs

theorem append_total {α : Type} (f : α → Nat) (xs ys : List α) :
    total f (xs ++ ys) = total f xs + total f ys := by
  induction xs <;> simp_all [total, Nat.add_assoc]

theorem total_le {α : Type} {f g : α → Nat} {xs : List α}
    (h : ∀ x ∈ xs, f x ≤ g x) : total f xs ≤ total g xs := by
  induction xs with
  | nil => exact Nat.le_refl _
  | cons x xs ih =>
    exact Nat.add_le_add (h x (by simp)) (ih fun y hy => h y (by simp [hy]))

-- The proof works for both objectives.
def cost (l2 : Bool) (d : Nat) := if l2 then d * d else d
variable (q : Bool)
theorem mono {a b : Nat} (h : a ≤ b) : cost q a ≤ cost q b := by
  cases q
  · exact h
  · exact Nat.mul_le_mul h h

def score (t : Tree) (xs : List Nat) :=
  total (fun w => cost q (steps fb t w + 1)) xs

def optimal (xs : List Nat) (t : Tree) :=
  solves fb t xs ∧ ∀ u, solves fb u xs → score fb q t xs ≤ score fb q u xs

def extension (d : Nat) : Nat → Nat
  | 0 => 0
  | k+1 => extension d k + cost q (d + k + 1)

theorem extend (ys : List Nat) (t : Tree) (xs : List Nat) (d : Nat)
    (h : solves fb t xs) (bound : ∀ w, steps fb t w + 1 ≤ d) :
    ∃ u, solves fb u (ys ++ xs) ∧
      score fb q u (ys ++ xs) ≤ score fb q t xs + extension q d ys.length ∧
      ∀ w, steps fb u w + 1 ≤ d + ys.length := by
  induction ys with
  | nil => exact ⟨t, h, Nat.le_refl _, bound⟩
  | cons y ys ih =>
    obtain ⟨u, hu, hs, hd⟩ := ih
    refine ⟨insertWord y u, ?_, ?_, ?_⟩
    · intro w hw
      simp only [List.cons_append, List.mem_cons] at hw
      rcases hw with rfl | hmem
      · exact (insert_new fb w u).1
      · exact (insert_old fb y w u (hu w hmem)).1
    · have old : score fb q (insertWord y u) (ys ++ xs) ≤ score fb q u (ys ++ xs) := by
        apply total_le
        intro w hw
        simp only [(insert_old fb y w u (hu w hw)).2, Nat.le_refl]
      have ny := mono q (Nat.add_le_add_right (Nat.le_trans
        (insert_new fb y u).2 (hd y)) 1)
      simp only [List.cons_append, List.length_cons, extension]
      change cost q (steps fb (insertWord y u) y + 1) + score fb q (insertWord y u) (ys ++ xs) ≤ _
      omega
    · intro w
      have := insert_height fb y w u
      have := hd w
      simp only [List.length_cons]
      omega

-- Removing answers can make the optimum shallower or deeper. To bound the
-- reverse insertion, eliminate all probes with only one possible continuation.
def branch (g p : Nat) (xs : List Nat) :=
  xs.filter (fun w => decide (w ≠ g ∧ fb g w = p))

theorem mem_branch (g p w : Nat) (xs : List Nat) :
    w ∈ branch fb g p xs ↔ w ∈ xs ∧ w ≠ g ∧ fb g w = p := by
  simp [branch]

def excess (k : Nat) := cost q k - cost q 2

def demand (start : Nat) : Nat → Nat
  | 0 => 0
  | n+1 => excess q (start+1) + demand (start+1) n

theorem omit_one (xs : List Nat) (p : Nat → Bool) (f : Nat → Nat) (v : Nat)
    (lo : ∀ x ∈ xs, v ≤ f x) (h : xs.filter p ≠ xs) :
    v + total f (xs.filter p) ≤ total f xs := by
  induction xs with
  | nil => simp at h
  | cons x xs ih =>
    have hx := lo x (by simp)
    cases e : p x with
    | true =>
      simp only [List.filter, e, ↓reduceIte, ne_eq, List.cons.injEq, true_and, and_self] at h ⊢
      have := ih (fun y hy => lo y (by simp [hy])) h
      simp only [total]
      omega
    | false =>
      have sub : total f (xs.filter p) ≤ total f xs := by
        clear ih h lo hx
        induction xs with
        | nil => exact Nat.le_refl _
        | cons z zs iz =>
          cases ez : p z <;> simp [List.filter, ez, total] <;> omega
      simp [List.filter, e, total]
      exact Nat.add_le_add hx sub

-- The returned tree has no longer path for any original word, and even
-- an unseen word cannot encounter more probes than the excess score permits.
theorem compress (t : Tree) (xs : List Nat) (k : Nat) (h : solves fb t xs) :
    ∃ u, (∀ w ∈ xs, wins fb u w ∧ steps fb u w ≤ steps fb t w) ∧
      ∀ w, demand q k (steps fb u w) ≤
        total (fun a => excess q (k + steps fb t a)) xs := by
  induction t generalizing xs k with
  | stop =>
    exact ⟨.stop, fun w hw => ⟨h w hw, Nat.le_refl _⟩, fun _ => Nat.zero_le _⟩
  | ask g next ih =>
    by_cases empty : xs = []
    · subst xs
      exact ⟨.stop, by simp, fun _ => Nat.zero_le _⟩
    have child : ∀ p, solves fb (next p) (branch fb g p xs) := by
      intro p w hw
      obtain ⟨hm, ne, rfl⟩ := (mem_branch fb g p w xs).mp hw
      simpa [wins, ne] using h w hm
    by_cases same : ∃ p, branch fb g p xs = xs
    · obtain ⟨p, eq⟩ := same
      obtain ⟨u, hu, hd⟩ := ih p _ k (child p)
      rw [eq] at hu hd
      have step : ∀ w ∈ xs, steps fb (next p) w ≤ steps fb (.ask g next) w := by
        intro w hw
        obtain ⟨_, ne, e⟩ := (mem_branch fb g p w xs).mp (eq.symm ▸ hw : w ∈ branch fb g p xs)
        simp [steps, ne, e]
      refine ⟨u, fun w hw => ⟨(hu w hw).1, Nat.le_trans (hu w hw).2 (step w hw)⟩, ?_⟩
      intro w
      apply Nat.le_trans (hd w)
      apply total_le
      intro a ha
      exact Nat.sub_le_sub_right (mono q (Nat.add_le_add_left (step a ha) k)) _
    · have children := fun p => ih p _ (k+1) (child p)
      let sub := fun p => Classical.choose (children p)
      have spec := fun p => Classical.choose_spec (children p)
      refine ⟨.ask g sub, ?_, ?_⟩
      · intro w hw
        by_cases ne : w = g
        · simp [wins, steps, ne]
        · have hmem := (mem_branch fb g (fb g w) w xs).mpr ⟨hw, ne, rfl⟩
          have hw' := (spec (fb g w)).1 w hmem
          simp only [steps, wins, if_neg ne]
          exact ⟨hw'.1, Nat.add_le_add_right hw'.2 1⟩
      · intro w
        let p := fb g w
        let f := fun a => excess q (k + steps fb (.ask g next) a)
        have lost : excess q (k+1) + total f (branch fb g p xs) ≤ total f xs := by
          apply omit_one
          · intro a ha
            exact Nat.sub_le_sub_right (mono q (Nat.add_le_add_left (positive fb (h a ha)) k)) _
          · exact fun eq => same ⟨p, eq⟩
        have rest : demand q (k+1) (steps fb (sub p) w) ≤ total f (branch fb g p xs) := by
          apply Nat.le_trans ((spec p).2 w)
          apply total_le
          intro a ha
          obtain ⟨_, ne, e⟩ := (mem_branch fb g p a xs).mp ha
          simp only [f, steps, if_neg ne, e, Nat.add_right_comm k 1, Nat.add_assoc, Nat.add_comm 1, Nat.le_refl]
        apply Nat.le_trans _ lost
        by_cases e : w = g
        · simp [steps, e, demand]
        · simp only [steps, if_neg e, demand]
          exact Nat.add_le_add_left rest _

-- No assumption about unused branches is needed: truncate at the observed depth.
def clip : Nat → Tree → Tree
  | 0, _ => .stop
  | _+1, .stop => .stop
  | n+1, .ask g next => .ask g fun p => clip n (next p)

theorem clip_height (n : Nat) (t : Tree) (w : Nat) : steps fb (clip n t) w ≤ n := by
  induction n generalizing t with
  | zero => simp [clip,steps]
  | succ n ih =>
    cases t with
    | stop => simp [clip,steps]
    | ask g next =>
      simp only [clip, steps]
      split
      · omega
      · exact Nat.add_le_add_right (ih _) 1

theorem clip_old (n : Nat) (t : Tree) (w : Nat) (hw : wins fb t w)
    (hd : steps fb t w ≤ n) :
    wins fb (clip n t) w ∧ steps fb (clip n t) w = steps fb t w := by
  induction n generalizing t with
  | zero => have := positive fb hw; omega
  | succ n ih =>
    cases t with
    | stop => simp [wins] at hw
    | ask g next =>
      by_cases e : w = g
      · simp [clip, wins, steps, e]
      · simp only [wins, steps, if_neg e, clip] at hw hd ⊢
        have h := ih (next (fb g w)) hw (by omega)
        exact ⟨h.1, congrArg Nat.succ h.2⟩

theorem score_parts (t : Tree) (xs ys : List Nat) :
    score fb q t (xs ++ ys) = score fb q t xs + score fb q t ys := append_total _ _ _

theorem surplus (t : Tree) (xs : List Nat) (h : solves fb t xs) :
    score fb q t xs = xs.length * cost q 2 +
      total (fun a => excess q (1 + steps fb t a)) xs := by
  induction xs with
  | nil => simp [score,total]
  | cons a xs ih =>
    have eq := ih (fun w hw => h w (by simp [hw]))
    have hh := mono q (show 2 ≤ steps fb t a + 1 from Nat.add_le_add_right (positive fb (h a (by simp))) 1)
    change cost q (steps fb t a + 1) + score fb q t xs = _
    simp only [List.length_cons, Nat.succ_mul, total, excess, Nat.add_comm 1 (steps fb t a)] at eq ⊢
    omega

theorem score_floor {t : Tree} {xs : List Nat} (h : solves fb t xs) :
    xs.length * cost q 2 ≤ score fb q t xs := by
  rw [surplus fb q t xs h]
  omega

theorem monotone_demand (k a b : Nat) (h : a ≤ b) :
    demand q k a ≤ demand q k b := by
  induction a generalizing k b with
  | zero => exact Nat.zero_le _
  | succ n ih =>
    cases b with
    | zero => omega
    | succ m => exact Nat.add_le_add_left (ih (k+1) m (by omega)) _

-- This is the exact increment of the depth loop in lazyPageWindow.
theorem demand_succ (k n : Nat) :
    demand q k (n+1) = demand q k n + excess q (k+n+1) := by
  induction n generalizing k with
  | zero => simp [demand]
  | succ n ih =>
    rw [demand, ih, demand, show k+1+n+1 = k+(n+1)+1 by omega]
    omega

theorem compare_extension (keep add : List Nat) (t u : Tree) (d : Nat)
    (h : solves fb t keep) (hd : ∀ w, steps fb t w + 1 ≤ d)
    (opt : optimal fb q (add ++ keep) u) :
    score fb q u (add ++ keep) ≤ score fb q t keep + extension q d add.length := by
  obtain ⟨v,hv,hs,_⟩ := extend fb q add t keep d h hd
  exact Nat.le_trans (opt.2 v hv) hs

-- One non-green feedback bucket. Old = removed ++ kept, new = added ++ kept.
structure Bucket where
  kept : List Nat
  removed : List Nat
  added : List Nat
  base : Tree
  updated : Tree

namespace Bucket
variable (b : Bucket)
def old := score fb q b.base (b.removed ++ b.kept)
def current := score fb q b.updated (b.added ++ b.kept)
def slack := b.old fb q - (b.removed.length + b.kept.length) * cost q 2
def valid (d : Nat) :=
  optimal fb q (b.removed ++ b.kept) b.base ∧
  optimal fb q (b.added ++ b.kept) b.updated ∧
  ∀ w ∈ b.kept, steps fb b.base w + 1 ≤ d

theorem upper (d : Nat) (hd : 1 ≤ d) (h : b.valid fb q d) :
    b.current fb q + b.removed.length * cost q 2 ≤
      b.old fb q + extension q d b.added.length := by
  let t := clip (d-1) b.base
  have hp : ∀ w ∈ b.kept, wins fb t w ∧ steps fb t w = steps fb b.base w := by
    intro w hw
    have := h.2.2 w hw
    exact clip_old fb _ _ _ (h.1.1 w (by simp [hw])) (by omega)
  have ht : score fb q t b.kept ≤ score fb q b.base b.kept := by
    apply total_le
    intro w hw
    simp only [(hp w hw).2, Nat.le_refl]
  have hu := compare_extension fb q b.kept b.added t b.updated d
    (fun w hw => (hp w hw).1) (fun w => by
      have hc : steps fb t w ≤ d-1 := clip_height fb _ _ _
      omega) h.2.1
  have hr := score_floor fb q (t := b.base) (xs := b.removed)
    (fun w hw => h.1.1 w (by simp [hw]))
  unfold old current
  rw [score_parts fb q b.base]
  omega

theorem lower (d r : Nat) (h : b.valid fb q d)
    (limit : b.slack fb q < demand q 1 r) :
    b.old fb q + b.added.length * cost q 2 ≤
      b.current fb q + extension q r b.removed.length := by
  have ha := score_floor fb q (t := b.updated) (xs := b.added)
    (fun w hw => h.2.1.1 w (by simp [hw]))
  have hr := score_floor fb q (t := b.base) (xs := b.removed)
    (fun w hw => h.1.1 w (by simp [hw]))
  have best : ∃ t, solves fb t b.kept ∧ score fb q t b.kept ≤ score fb q b.base b.kept ∧
      score fb q t b.kept ≤ score fb q b.updated b.kept := by
    rcases Nat.le_total (score fb q b.base b.kept) (score fb q b.updated b.kept) with le | le
    · exact ⟨b.base, fun w hw => h.1.1 w (by simp [hw]), Nat.le_refl _, le⟩
    · exact ⟨b.updated, fun w hw => h.2.1.1 w (by simp [hw]), le, Nat.le_refl _⟩
  obtain ⟨t,ht,ho,hn⟩ := best
  obtain ⟨u,hu,hd⟩ := compress fb q t b.kept 1 ht
  have cap : ∀ w, steps fb u w + 1 ≤ r := by
    intro w
    apply Nat.le_of_not_lt
    intro bad
    have h1 := monotone_demand q 1 r (steps fb u w) (by omega)
    have h2 := hd w
    have h3 := surplus fb q t b.kept ht
    unfold slack old at limit
    rw [score_parts, Nat.add_mul] at limit
    omega
  have hs : score fb q u b.kept ≤ score fb q t b.kept := by
    apply total_le
    intro w hw
    exact mono q (Nat.add_le_add_right (hu w hw).2 1)
  have hh := compare_extension fb q b.kept b.removed u b.base r
    (fun w hw => (hu w hw).1) cap h.1
  unfold old current
  rw [score_parts fb q b.updated]
  omega
end Bucket

-- Combining independently optimal subtrees is globally optimal for a fixed opener.
-- Here and below the one possible green answer is accounted for separately.
theorem independent (bs : List Bucket) (d : Nat)
    (h : ∀ b ∈ bs, b.valid fb q d) (alt : Bucket → Tree)
    (ok : ∀ b ∈ bs, solves fb (alt b) (b.added ++ b.kept)) :
    total (Bucket.current fb q) bs ≤
      total (fun b => score fb q (alt b) (b.added ++ b.kept)) bs :=
  total_le fun b hb => (h b hb).2.1.2 _ (ok b hb)

theorem superadd (d a b : Nat) :
    extension q d a + extension q d b ≤ extension q d (a+b) := by
  induction b with
  | zero => simp [extension]
  | succ n ih =>
    change extension q d a + (extension q d n + cost q (d+n+1)) ≤
      extension q d (a+n) + cost q (d+(a+n)+1)
    have := mono q (show d+n+1 ≤ d+(a+n)+1 by omega)
    omega

def added (b : Bucket) := b.added.length
def removed (b : Bucket) := b.removed.length
def kept (b : Bucket) := b.kept.length

theorem grouped (bs : List Bucket) (d : Nat) :
    total (fun b => extension q d (added b)) bs ≤ extension q d (total added bs) := by
  induction bs with
  | nil => exact Nat.le_refl _
  | cons b bs ih =>
    exact Nat.le_trans (Nat.add_le_add_left ih _) (superadd q d (added b) (total added bs))

theorem grouped_upper (bs : List Bucket) (d : Nat) (hd : d ≥ 1)
    (h : ∀ b ∈ bs, b.valid fb q d) :
    total (Bucket.current fb q) bs + total removed bs * cost q 2 ≤
      total (Bucket.old fb q) bs + total (fun b => extension q d (added b)) bs := by
  induction bs with
  | nil => simp [total]
  | cons b bs ih =>
    have head := b.upper fb q d hd (h b (by simp))
    have tail := ih (fun a ha => h a (by simp [ha]))
    simp only [total, Nat.add_mul, removed, added] at tail ⊢
    omega

theorem floors (bs : List Bucket) (d : Nat) (h : ∀ b ∈ bs, b.valid fb q d) :
    total (Bucket.old fb q) bs = (total removed bs + total kept bs) * cost q 2 +
        total (Bucket.slack fb q) bs ∧
    (total added bs + total kept bs) * cost q 2 ≤ total (Bucket.current fb q) bs := by
  induction bs with
  | nil => simp [total]
  | cons b bs ih =>
    obtain ⟨ho, hn⟩ := ih (fun a ha => h a (by simp [ha]))
    have ob := score_floor fb q (h b (by simp)).1.1
    have nb := score_floor fb q (h b (by simp)).2.1.1
    simp only [total, Bucket.slack, Bucket.old, Bucket.current, List.length_append,
      added, removed, kept, Nat.add_mul] at ob nb ho hn ⊢
    omega

-- The JS loop stops when the next depth would exceed the entire surplus.
-- If there are no removals, r is irrelevant, since extension r 0 is zero.
theorem reverse_bound (bs : List Bucket) (d r : Nat)
    (h : ∀ b ∈ bs, b.valid fb q d)
    (limit : total removed bs = 0 ∨ total (Bucket.slack fb q) bs < demand q 1 r) :
    total (Bucket.old fb q) bs + total added bs * cost q 2 ≤
      total (Bucket.current fb q) bs + extension q r (total removed bs) := by
  induction bs with
  | nil => simp [total]
  | cons b bs ih =>
    have hb := h b (by simp)
    simp only [total] at limit
    have tail := ih (fun a ha => h a (by simp [ha])) (by omega)
    have head : b.old fb q + added b * cost q 2 ≤ b.current fb q + extension q r (removed b) := by
      rcases limit with none | lim
      · have empty : b.removed = [] := by simpa [removed] using (show removed b = 0 by omega)
        have opt := hb.1
        rw [empty, List.nil_append] at opt
        have lo := opt.2 b.updated (fun w hw => hb.2.1.1 w (by simp [hw]))
        have fl := score_floor fb q (xs := b.added) (t := b.updated)
          (fun w hw => hb.2.1.1 w (by simp [hw]))
        unfold Bucket.old Bucket.current added
        rw [empty, List.nil_append, score_parts]
        omega
      · exact b.lower fb q d r hb (by omega)
    have comb := superadd q r (removed b) (total removed bs)
    simp only [total, Nat.add_mul]
    omega

-- Self-matches solve in one turn and cannot change any non-green branch.
theorem interval (bs : List Bucket) (d r oldGreen newGreen : Nat)
    (hd : d ≥ 1) (h : ∀ b ∈ bs, b.valid fb q d)
    (limit : total removed bs = 0 ∨ total (Bucket.slack fb q) bs < demand q 1 r) :
    let s := total (Bucket.old fb q) bs + oldGreen
    let v := total (Bucket.current fb q) bs + newGreen
    let cap := s - (oldGreen + total removed bs * cost q 2)
    let lo := max (total kept bs * cost q 2) (s - (oldGreen + extension q r (total removed bs)))
    lo + newGreen + total added bs * cost q 2 ≤ v ∧
    v ≤ cap + newGreen + total (fun b => extension q d (added b)) bs ∧
    cap + newGreen + total (fun b => extension q d (added b)) bs ≤
      cap + newGreen + extension q d (total added bs) := by
  have lo := reverse_bound fb q bs d r h limit
  have hi := grouped_upper fb q bs d hd h
  have better := grouped q bs d
  have fl := (floors fb q bs d h).2
  rw [Nat.add_mul] at fl
  dsimp only
  omega

-- Replacing exactly the feedback buckets touched by an addition or removal.
-- 'domain' fixes the common order used for both filters. 'metric' can
-- select the optimal score, total turns or any bin of a canonical histogram.
def members (domain : List Nat) (pattern : Nat → Nat) (present : Nat → Bool) (p : Nat) :=
  domain.filter (fun w => present w && decide (pattern w = p))

def touched (domain : List Nat) (pattern : Nat → Nat) (old now : Nat → Bool) (p : Nat) :=
  domain.any (fun w => (old w != now w) && decide (pattern w = p))

theorem unchanged (domain : List Nat) (pattern : Nat → Nat) (old now : Nat → Bool)
    (p : Nat) (h : touched domain pattern old now p = false) :
    members domain pattern old p = members domain pattern now p := by
  induction domain with
  | nil => rfl
  | cons w ws ih =>
    simp only [touched, List.any_cons, Bool.or_eq_false_iff] at h
    have tail := ih h.2
    unfold members at tail ⊢
    rw [List.filter_cons, List.filter_cons, tail]
    by_cases hp : pattern w = p
    · have eq : old w = now w := by simpa [hp] using h.1
      simp [eq]
    · simp [hp]

theorem lazy_exact (domain ps : List Nat) (pattern : Nat → Nat) (old now : Nat → Bool)
    (metric : Nat → List Nat → Nat) :
    let value := fun state p => metric p (members domain pattern state p)
    let changed := ps.filter (touched domain pattern old now)
    total (value old) ps + total (value now) changed =
      total (value now) ps + total (value old) changed := by
  dsimp only
  induction ps with
  | nil => rfl
  | cons p ps ih =>
    cases h : touched domain pattern old now p with
    | false =>
      simp only [List.filter_cons, h, Bool.false_eq_true, ↓reduceIte, total,
        unchanged domain pattern old now p h]
      omega
    | true =>
      simp only [List.filter_cons, h, ↓reduceIte, total]
      omega

-- Closed forms for empty, one- and two-answer non-green buckets.
theorem small_scores (x y : Nat) (ne : x ≠ y) (t : Tree) :
    score fb q t [] = 0 ∧
    (optimal fb q [x] t → score fb q t [x] = cost q 2) ∧
    (optimal fb q [x,y] t → score fb q t [x,y] = cost q 2 + cost q 3) := by
  refine ⟨rfl, ?_, ?_⟩
  · intro h
    have hi := h.2 (.ask x (fun _ => .stop)) (by simp [solves,wins])
    have lo := score_floor fb q h.1
    simp [score, total, steps] at hi lo ⊢
    omega
  · intro h
    have hi := h.2 (.ask x (fun _ => .ask y (fun _ => .stop)))
      (by simp [solves, wins, Ne.symm ne])
    simp [score, total, steps, Ne.symm ne] at hi
    apply Nat.le_antisymm hi
    have wx := h.1 x (by simp)
    have wy := h.1 y (by simp)
    have ax := positive fb wx
    have ay := positive fb wy
    have both : 2 ≤ steps fb t x ∨ 2 ≤ steps fb t y := by
      cases t with
      | stop => simp [wins] at wx
      | ask g next =>
        by_cases ex : x = g
        · have ey : y ≠ g := by omega
          simp only [wins, if_neg ey] at wy
          right
          simp only [steps, if_neg ey]
          exact Nat.add_le_add_right (positive fb wy) 1
        · simp only [wins, if_neg ex] at wx
          left
          simp only [steps, if_neg ex]
          exact Nat.add_le_add_right (positive fb wx) 1
    cases both with
    | inl hx =>
      rw [Nat.add_comm (cost q 2)]
      exact Nat.add_le_add (mono q (by omega)) (mono q (by omega))
    | inr hy => exact Nat.add_le_add (mono q (by omega)) (mono q (by omega))

-- Recovering a safe height when the final saved histogram bin is "8 or later".
theorem total_member {α : Type} (f : α → Nat) (xs : List α) (a : α) (h : a ∈ xs) :
    f a ≤ total f xs := by
  induction xs with
  | nil => simp at h
  | cons b bs ih =>
    simp only [List.mem_cons] at h
    simp only [total]
    rcases h with rfl | tail
    · omega
    · have := ih tail; omega

theorem histogram_cap (depths : List Nat) (x : Nat) (hx : x ∈ depths) :
    cost q x ≤ cost q 8 + (total (cost q) depths -
      total (fun d => cost q (min d 8)) depths) := by
  let diff := fun d => cost q d - cost q (min d 8)
  have eq : total (cost q) depths =
      total (fun d => cost q (min d 8)) depths + total diff depths := by
    clear hx
    induction depths with
    | nil => rfl
    | cons d ds ih =>
      simp only [total, diff] at ih ⊢
      have := mono q (Nat.min_le_left d 8)
      omega
  have one := total_member diff depths x hx
  change cost q x - cost q (min x 8) ≤ total diff depths at one
  have := mono q (Nat.min_le_right x 8)
  omega

theorem height_from_cap {d x : Nat} (h : cost q x < cost q (d+1)) : x ≤ d := by
  apply Nat.le_of_not_lt
  intro bad
  have := mono q (show d+1 ≤ x by omega)
  omega

-- Page keys are ordered by integer score and then by dictionary index.
theorem key_order (width sa sb a b : Nat) (ha : a < width) (hb : b < width) :
    sa * width + a < sb * width + b ↔ sa < sb ∨ (sa = sb ∧ a < b) := by
  have inc : ∀ i j : Nat, i < j → i * width + width ≤ j * width := by
    intro i j lt
    rw [← Nat.succ_mul]
    exact Nat.mul_le_mul_right width lt
  rcases Nat.lt_trichotomy sa sb with h | h | h
  · have := inc _ _ h; omega
  · subst sa; omega
  · have := inc _ _ h; omega

structure Row where
  lo : Nat
  exactKey : Nat
  hi : Nat
  low : lo ≤ exactKey
  high : exactKey ≤ hi

def count (xs : List Row) (p : Row → Prop) [DecidablePred p] :=
  total (fun x => if p x then 1 else 0) xs

theorem counts {p r : Row → Prop} [DecidablePred p] [DecidablePred r]
    (xs : List Row) (h : ∀ x, p x → r x) : count xs p ≤ count xs r := by
  apply total_le
  intro x _
  by_cases hp : p x
  · simp [hp, h x hp]
  · simp [hp]

def rank (xs : List Row) (x : Row) := count xs (fun y => y.exactKey < x.exactKey)

-- first = (start+1)th lower endpoint, last = end-th upper endpoint.
-- Keys are unique, so these counts define the endpoints exactly.
theorem page_bounds (xs : List Row) (first last start finish : Nat)
    (left : count xs (fun y => y.lo < first) = start)
    (right : count xs (fun y => y.hi ≤ last) = finish)
    (x : Row) (mem : x ∈ xs) (a : start ≤ rank xs x) (b : rank xs x < finish) :
    first ≤ x.exactKey ∧ x.exactKey ≤ last := by
  constructor
  · apply Nat.le_of_not_lt
    intro bad
    have strict : ∀ ys : List Row, x ∈ ys →
        rank ys x < count ys (fun y => y.lo < first) := by
      intro ys hy
      induction ys with
      | nil => simp at hy
      | cons y ys ih =>
        have weak : rank ys x ≤ count ys (fun z => z.lo < first) :=
          counts ys fun z hz => Nat.lt_trans (Nat.lt_of_le_of_lt z.low hz) bad
        simp only [List.mem_cons] at hy
        change (if y.exactKey < x.exactKey then 1 else 0) + rank ys x <
            (if y.lo < first then 1 else 0) + count ys (fun z => z.lo < first)
        rcases hy with rfl | tail
        · have := x.low
          split <;> split <;> omega
        · have := ih tail
          have := y.low
          split <;> split <;> omega
    have := strict xs mem
    omega
  · apply Nat.le_of_not_lt
    intro bad
    have inc : count xs (fun y => y.hi ≤ last) ≤ rank xs x :=
      counts xs fun y hy => Nat.lt_of_le_of_lt (Nat.le_trans y.high hy) bad
    omega

theorem offset (xs : List Row) (first last : Nat) (x : Row)
    (a : first ≤ x.exactKey) (b : x.exactKey ≤ last) :
    rank xs x = count xs (fun y => y.hi < first) +
      rank (xs.filter (fun y => decide (first ≤ y.hi ∧ y.lo ≤ last))) x := by
  induction xs with
  | nil => rfl
  | cons y ys ih =>
    have := y.low
    have := y.high
    by_cases keep : first ≤ y.hi ∧ y.lo ≤ last
    · simp only [List.filter_cons, decide_eq_true keep, ↓reduceIte]
      simp only [rank, count, total] at ih ⊢
      split <;> split <;> omega
    · simp only [List.filter_cons, decide_eq_false keep, Bool.false_eq_true, ↓reduceIte]
      simp only [rank, count, total] at ih ⊢
      split <;> split <;> omega

theorem cutoff (xs : List Row) (x : Row) (k c : Nat)
    (ready : k ≤ count xs (fun y => y.exactKey ≤ c)) (late : c < x.lo) :
    k ≤ rank xs x :=
  Nat.le_trans ready (counts xs fun _ h => Nat.lt_of_le_of_lt h (Nat.lt_of_lt_of_le late x.low))

-- A cache hit may collapse an interval only if it belongs to the same
-- position and objective. This construction works independently for each row.
def mixedRow {Position : Type} [DecidableEq Position] (value : Position → Nat)
    (now saved : Position) (cached lo hi : Nat)
    (hit : cached = value saved) (low : lo ≤ value now) (high : value now ≤ hi) : Row :=
  if h : now = saved then
    ⟨cached, value now, cached, by rw [h, hit]; exact Nat.le_refl _,
      by rw [h, hit]; exact Nat.le_refl _⟩
  else ⟨lo, value now, hi, low, high⟩

theorem mixed_exact {Position : Type} [DecidableEq Position] (value : Position → Nat)
    (now saved : Position) (cached lo hi : Nat)
    (hit : cached = value saved) (low : lo ≤ value now) (high : value now ≤ hi) :
    (mixedRow value now saved cached lo hi hit low high).exactKey = value now := by
  unfold mixedRow
  split <;> rfl
/- A reference list is selected independently for each opening guess.
The reference can be an embedded snapshot, a more recent computation, or
a different version on every row. All lists use the same dictionary, cost
and deterministic subsolver. 'saved' is indexed by the actual list version. -/
theorem per_guess_delta {V : Type} (domain ps guesses : List Nat)
    (pattern : Nat → Nat → Nat) (state : V → Nat → Bool) (base : Nat → V)
    (now : V) (metric : Nat → Nat → List Nat → Nat) (saved : Nat → V → Nat)
    (correct : ∀ g ∈ guesses, saved g (base g) =
      total (fun p => metric g p (members domain (pattern g) (state (base g)) p)) ps) :
    ∀ g ∈ guesses,
      let old := state (base g)
      let cur := state now
      let change := ps.filter (touched domain (pattern g) old cur)
      let value := fun s p => metric g p (members domain (pattern g) s p)
      saved g (base g) + total (value cur) change - total (value old) change =
        total (value cur) ps := by
  intro g hg
  dsimp only
  rw [correct g hg]
  have h := lazy_exact domain ps (pattern g) (state (base g)) (state now) (metric g)
  dsimp only at h
  omega

-- Exact saved heights of unchanged buckets can be carried forward. The
-- height function is for the same canonical continuation in both lists.
theorem reuse_height (domain : List Nat) (pattern : Nat → Nat) (old now : Nat → Bool)
    (height : List Nat → Nat) (p bound : Nat)
    (valid : height (members domain pattern old p) ≤ bound)
    (unchangedPattern : touched domain pattern old now p = false) :
    height (members domain pattern now p) ≤ bound := by
  rw [← unchanged domain pattern old now p unchangedPattern]
  exact valid

theorem extension_mono (d D n : Nat) (le : d ≤ D) :
    extension q d n ≤ extension q D n := by
  induction n with
  | zero => exact Nat.le_refl _
  | succ n ih =>
    exact Nat.add_le_add ih (mono q (by omega))

-- The caller can use a different depth per feedback pattern. A missing
-- height can always be replaced with the parent guess's certified height.
theorem local_upper (bs : List Bucket) (depth : Bucket → Nat)
    (valid : ∀ b ∈ bs, 1 ≤ depth b ∧ b.valid fb q (depth b)) :
    total (Bucket.current fb q) bs + total removed bs * cost q 2 ≤
      total (Bucket.old fb q) bs + total (fun b => extension q (depth b) (added b)) bs := by
  induction bs with
  | nil => simp [total]
  | cons b bs ih =>
    obtain ⟨hd,hb⟩ := valid b (by simp)
    have head := b.upper fb q _ hd hb
    have tail := ih (fun a ha => valid a (by simp [ha]))
    simp only [total, Nat.add_mul, removed, added] at tail ⊢
    omega

theorem local_interval (bs : List Bucket) (depth : Bucket → Nat) (D r oldGreen newGreen : Nat)
    (valid : ∀ b ∈ bs, 1 ≤ depth b ∧ b.valid fb q (depth b) ∧ depth b ≤ D)
    (limit : total removed bs = 0 ∨ total (Bucket.slack fb q) bs < demand q 1 r) :
    let s := total (Bucket.old fb q) bs + oldGreen
    let v := total (Bucket.current fb q) bs + newGreen
    let cap := s - (oldGreen + total removed bs * cost q 2)
    let lo := max (total kept bs * cost q 2) (s - (oldGreen + extension q r (total removed bs)))
    let extra := total (fun b => extension q (depth b) (added b)) bs
    lo + newGreen + total added bs * cost q 2 ≤ v ∧
    v ≤ cap + newGreen + extra ∧
    extra ≤ total (fun b => extension q D (added b)) bs := by
  have base : ∀ b ∈ bs, b.valid fb q D := by
    intro b hb
    obtain ⟨_, ⟨o,c,w⟩, le⟩ := valid b hb
    exact ⟨o,c, fun x hx => Nat.le_trans (w x hx) le⟩
  have lo := reverse_bound fb q bs D r base limit
  have hi := local_upper fb q bs depth (fun b hb => ⟨(valid b hb).1,(valid b hb).2.1⟩)
  have fl := (floors fb q bs D base).2
  rw [Nat.add_mul] at fl
  dsimp only
  refine ⟨by omega, by omega, ?_⟩
  apply total_le
  intro b hb
  exact extension_mono q _ _ _ (valid b hb).2.2

-- Historical intervals can only be combined for the SAME target score.
-- Intersecting any finite collection preserves it, including tied keys.
structure Interval (value : Nat) where
  lo : Nat
  hi : Nat
  lower : lo ≤ value
  upper : value ≤ hi

variable {v : Nat}

def intersect (a b : Interval v) : Interval v :=
  ⟨max a.lo b.lo, min a.hi b.hi,
    Nat.max_le.mpr ⟨a.lower,b.lower⟩, Nat.le_min.mpr ⟨a.upper,b.upper⟩⟩

theorem history_intersection (a : Interval v) (xs : List (Interval v)) :
    let out := xs.foldl intersect a
    out.lo ≤ v ∧ v ≤ out.hi ∧
      ∀ b ∈ a :: xs, b.lo ≤ out.lo ∧ out.hi ≤ b.hi := by
  induction xs generalizing a with
  | nil => simp [a.lower, a.upper]
  | cons x xs ih =>
    obtain ⟨l,h,all⟩ := ih (intersect a x)
    have first := all (intersect a x) (by simp)
    change max a.lo x.lo ≤ (xs.foldl intersect (intersect a x)).lo ∧
      (xs.foldl intersect (intersect a x)).hi ≤ min a.hi x.hi at first
    refine ⟨l,h,?_⟩
    intro b hb
    simp only [List.mem_cons] at hb
    simp only [List.foldl_cons]
    rcases hb with rfl | rfl | tail
    · omega
    · omega
    · exact all b (by simp [tail])

-- A completion (or an extra history hit) may tighten any set of rows at
-- once. A refinement never changes a true key, even with tied scores.
def Refines (f : Row → Row) :=
  ∀ y, (f y).exactKey = y.exactKey ∧ y.lo ≤ (f y).lo ∧ (f y).hi ≤ y.hi

def collapse (done : Row → Bool) (y : Row) : Row :=
  if done y then ⟨y.exactKey, y.exactKey, y.exactKey, Nat.le_refl _, Nat.le_refl _⟩ else y

theorem collapse_refines (done : Row → Bool) : Refines (collapse done) := by
  intro y
  unfold collapse
  split <;> simp [y.low, y.high]

theorem rank_stable (xs : List Row) (f : Row → Row) (ok : Refines f) (x : Row) :
    rank (xs.map f) (f x) = rank xs x := by
  induction xs with
  | nil => rfl
  | cons y ys ih =>
    simp only [rank, count, total, List.map_cons, (ok y).1, (ok x).1] at ih ⊢
    rw [ih]

theorem narrower (xs : List Row) (f : Row → Row) (ok : Refines f) (k : Nat) :
    count (xs.map f) (fun y => y.lo < k) ≤ count xs (fun y => y.lo < k) ∧
    count xs (fun y => y.hi ≤ k) ≤ count (xs.map f) (fun y => y.hi ≤ k) := by
  induction xs with
  | nil => exact ⟨Nat.le_refl _, Nat.le_refl _⟩
  | cons y ys ih =>
    obtain ⟨_,hl,hu⟩ := ok y
    simp only [count, total, List.map_cons] at ih ⊢
    constructor <;> split <;> split <;> omega

-- The first lower key can only rise, and the last upper key can only
-- fall. Thus outside rows need never return to the queue.
theorem endpoints (xs : List Row) (f : Row → Row) (ok : Refines f)
    (start finish first last nextFirst nextLast : Nat)
    (a : count xs (fun y => y.lo < first) = start)
    (b : count xs (fun y => y.hi ≤ last) = finish)
    (c : start < count (xs.map f) (fun y => y.lo ≤ nextFirst))
    (d : count (xs.map f) (fun y => y.hi < nextLast) < finish) :
    first ≤ nextFirst ∧ nextLast ≤ last := by
  constructor
  · apply Nat.le_of_not_lt
    intro h
    have inc : count (xs.map f) (fun y => y.lo ≤ nextFirst) ≤
        count (xs.map f) (fun y => y.lo < first) :=
      counts _ fun y le => Nat.lt_of_le_of_lt le h
    have := (narrower xs f ok first).1
    omega
  · apply Nat.le_of_not_lt
    intro h
    have inc : count (xs.map f) (fun y => y.hi ≤ last) ≤
        count (xs.map f) (fun y => y.hi < nextLast) :=
      counts _ fun y le => Nat.lt_of_le_of_lt le h
    have := (narrower xs f ok last).2
    omega

-- At every dispatch, the new window retains every true page member
-- and counts exactly how many ranks to subtract when rendering.
theorem dynamic_page (xs : List Row) (f : Row → Row) (ok : Refines f)
    (first last start finish : Nat)
    (a : count (xs.map f) (fun y => y.lo < first) = start)
    (b : count (xs.map f) (fun y => y.hi ≤ last) = finish)
    (x : Row) (mem : x ∈ xs) (l : start ≤ rank xs x) (r : rank xs x < finish) :
    let kept := (xs.map f).filter (fun y => decide (first ≤ y.hi ∧ y.lo ≤ last))
    f x ∈ kept ∧ rank xs x = count (xs.map f) (fun y => y.hi < first) + rank kept (f x) := by
  have eq := rank_stable xs f ok x
  have hx : f x ∈ xs.map f := List.mem_map.mpr ⟨x,mem,rfl⟩
  obtain ⟨left,right⟩ := page_bounds _ _ _ _ _ a b _ hx (by omega) (by omega)
  constructor
  · exact List.mem_filter.mpr ⟨hx, decide_eq_true ⟨Nat.le_trans left (f x).high,
      Nat.le_trans (f x).low right⟩⟩
  · exact eq.symm.trans (offset _ _ _ _ left right)
end LazyBounds

#print axioms LazyBounds.interval
#print axioms LazyBounds.independent
#print axioms LazyBounds.demand_succ
#print axioms LazyBounds.lazy_exact
#print axioms LazyBounds.small_scores
#print axioms LazyBounds.histogram_cap
#print axioms LazyBounds.height_from_cap
#print axioms LazyBounds.key_order
#print axioms LazyBounds.page_bounds
#print axioms LazyBounds.offset
#print axioms LazyBounds.cutoff
#print axioms LazyBounds.mixed_exact
#print axioms LazyBounds.per_guess_delta
#print axioms LazyBounds.reuse_height
#print axioms LazyBounds.extension_mono
#print axioms LazyBounds.local_upper
#print axioms LazyBounds.local_interval
#print axioms LazyBounds.history_intersection
#print axioms LazyBounds.collapse_refines
#print axioms LazyBounds.rank_stable
#print axioms LazyBounds.narrower
#print axioms LazyBounds.endpoints
#print axioms LazyBounds.dynamic_page
