/* Hold'em Plus position-aware, fold-equity model: who should open, and who should call an open, at every seat of
 * every table size from 2 to 10 players.
 *
 * It sits beside holdem_plus_equity.c and reuses that file's hand evaluator unchanged (the file is included
 * below with its main() renamed), so both programs score showdowns the same, already-validated way.
 *
 * The game it solves is push-or-fold: the standard short-stack model, exact within its own rules because every
 * hand that is played goes all in before the flop, so nothing after the flop needs modelling.
 *   - Blinds 0.5 and 1 big blind, every player starts with the same stack (10 and 20 big blinds by default).
 *     Everyone before the opener has folded.
 *   - The opener moves all in or folds. Each player behind, in turn, calls all in or folds.
 *   - Callers and the opener see all the cards (flop, a plus card each, turn, river) and the best hand wins.
 *   - Position is who is still to act behind the opener, the blinds' dead money and their cheaper calls.
 *   - The players behind hold random cards. The hands of players who have already folded, before the opener or
 *     between the opener and the caller being solved, are not removed from the deck.
 *   - Each player behind has one calling range, a best response computed as if every player before them had folded
 *     (later players are counted at their average calls). It is also used when someone has already called, so
 *     over-calls are looser than they should be. The opener's result counts every caller.
 * Ranges come from fictitious play: each round, callers best-respond to the opener's average strategy so far and
 * the opener best-responds to the callers' average strategy; each side's average then absorbs the new response.
 * A hand is in a final range when it was the best response in at least half the rounds, later rounds counting
 * for more (the averages are linearly weighted).
 * An earlier draft modelled a 2.5 big blind raise with calls only and no re-raises. That game has no answer worth
 * printing: with nobody allowed to re-raise, calling with almost anything is right, so it is not kept.
 * Build:  gcc -O2 -o fold_equity sim/fold_equity.c -lm      (add -fopenmp to use every core; results are identical)
 * Run:    ./fold_equity [--trials N] [--rounds R] [--seed S] [--stacks 10,20] > static/fold-equity.json
 * Every random stream is seeded from (seed, table size, seat, hand), so the output does not depend on thread count.
 */
#define main holdem_plus_equity_main
#pragma GCC diagnostic push
#pragma GCC diagnostic ignored "-Wunused-function"
#include "holdem_plus_equity.c"
#pragma GCC diagnostic pop
#undef main

#define MAXSTACKS 4
static int NCARDS = 8;   /* 8: Hold'em Plus (the plus card is the 8th card); 7: Texas Hold'em, for checking the model */

typedef struct { u64 s; } Rng;
static inline u64 rr(Rng *g) { g->s ^= g->s << 13; g->s ^= g->s >> 7; g->s ^= g->s << 17; return g->s; }
static inline int rbelow(Rng *g, int n) { return (int)(rr(g) % (u64)n); }
static u64 mix(u64 x) { x += 0x9E3779B97F4A7C15ULL; x = (x ^ (x >> 30)) * 0xBF58476D1CE4E5B9ULL; x = (x ^ (x >> 27)) * 0x94D049BB133111EBULL; x ^= x >> 31; return x ? x : 1; }

/* The 1,326 two-card combos, grouped by the 169 starting-hand classes (grid order, as in the equity file). */
static int CA[1326], CB[1326], CK[1326], NCOMB;
static int KFIRST[169], KCOUNT[169];
static int class_of(int a, int b) {
  int ra = a >> 2, rb = b >> 2, i, j;
  if (ra < rb) { int t = ra; ra = rb; rb = t; }
  i = 12 - ra; j = 12 - rb;           /* i <= j */
  if (ra == rb) return i * 13 + i;
  return ((a & 3) == (b & 3)) ? i * 13 + j : j * 13 + i;   /* suited above the diagonal, offsuit below */
}
static void build_combos(void) {
  int tmpA[169][12], tmpB[169][12], n[169] = {0};
  for (int a = 0; a < 52; a++) for (int b = a + 1; b < 52; b++) { int k = class_of(a, b); tmpA[k][n[k]] = a; tmpB[k][n[k]] = b; n[k]++; }
  NCOMB = 0;
  for (int k = 0; k < 169; k++) { KFIRST[k] = NCOMB; KCOUNT[k] = n[k]; for (int c = 0; c < n[k]; c++) { CA[NCOMB] = tmpA[k][c]; CB[NCOMB] = tmpB[k][c]; CK[NCOMB] = k; NCOMB++; } }
}

/* One opening seat: `behind` players still to act; `blinds_behind` of them are blinds (the last ones to act);
 * the opener has posted `posted` (0, 0.5 for the small blind). post[i] is what defender i has posted. */
typedef struct { int behind; double posted; double post[MAXOP]; int type[MAXOP]; } Seat;
enum { T_OTHER, T_SB, T_BB };

static Seat seat_for(int players, int behind) {
  Seat s; s.behind = behind; s.posted = 0;
  if (players == 2 || behind == 1) { s.posted = 0.5; s.post[0] = 1; s.type[0] = T_BB; return s; }  /* opener is the small blind */
  for (int i = 0; i < behind - 2; i++) { s.post[i] = 0; s.type[i] = T_OTHER; }
  s.post[behind - 2] = 0.5; s.type[behind - 2] = T_SB;
  s.post[behind - 1] = 1;   s.type[behind - 1] = T_BB;
  return s;
}

static inline double unif(Rng *g) { return (double)(rr(g) >> 11) / 9007199254740992.0; }
static inline int plays(Rng *g, double w) { return w >= 1 || (w > 0 && unif(g) < w); }

/* Net big blinds won, compared with folding, by the player in `role` holding class h:
 *   role -1: the opener, with every defender still to act;
 *   role  i: defender i facing the all-in, every earlier defender having folded and every later one still to act.
 * The opener's hand is drawn from its average range `open`, defender j calls with average range call[j]. */
static double play_ev(int role, int h, const Seat *st, const double *open, double call[MAXOP][169], double stack,
                      long N, u64 seed, double *se) {
  Rng g = { seed };
  int nb = st->behind, first_late = role < 0 ? 0 : role + 1, late = nb - first_late;
  int pool[1326], np = 0;
  if (role >= 0) { for (int c = 0; c < NCOMB; c++) if (open[CK[c]] > 0) pool[np++] = c; if (!np) { *se = 0; return 0; } }
  double posted = role < 0 ? st->posted : st->post[role], early_dead = 0;
  if (role >= 0) for (int j = 0; j < role; j++) early_dead += st->post[j];
  double s = 0, s2 = 0;
  for (long n = 0; n < N; n++) {
    int hc = KFIRST[h] + rbelow(&g, KCOUNT[h]), a = CA[hc], b = CB[hc], x = -1, y = -1;
    if (role >= 0) {           /* the opener's hand, from its range and not sharing a card with ours */
      int v, tries = 0;
      do { v = pool[rbelow(&g, np)]; x = CA[v]; y = CB[v]; }
      while ((x == a || x == b || y == a || y == b || unif(&g) >= open[CK[v]]) && ++tries < 100000);
      if (tries >= 100000) { *se = 0; return 0; }   /* our hand blocks the whole range */
    }
    int d[52], m = 0; for (int c = 0; c < 52; c++) if (c != a && c != b && c != x && c != y) d[m++] = c;
    int need = 2 * late + 5 + late + 2;   /* later defenders' cards, the board, a plus card for everyone who can play */
    for (int i = 0; i < need; i++) { int j = i + rbelow(&g, m - i); int t = d[i]; d[i] = d[j]; d[j] = t; }
    int *bd = d + 2 * late, *plus = d + 2 * late + 5;
    uint32_t theirs[MAXOP + 1]; int no = 0; double dead = early_dead;
    if (role >= 0) { int o[8] = { x, y, bd[0], bd[1], bd[2], bd[3], bd[4], plus[late + 1] }; theirs[no++] = ev(o, NCARDS); }
    for (int i = 0; i < late; i++) {
      int dj = first_late + i, k = class_of(d[2 * i], d[2 * i + 1]);
      if (plays(&g, call[dj][k])) { int o[8] = { d[2 * i], d[2 * i + 1], bd[0], bd[1], bd[2], bd[3], bd[4], plus[i] }; theirs[no++] = ev(o, NCARDS); }
      else dead += st->post[dj];
    }
    double xv;
    if (!no) xv = 1.5;                                   /* the opener takes both blinds, whatever seat it opened from */
    else {
      int me[8] = { a, b, bd[0], bd[1], bd[2], bd[3], bd[4], plus[late] };
      double pot = stack * (1 + no) + dead;
      xv = share(ev(me, NCARDS), theirs, no) * pot - stack + posted;
    }
    s += xv; s2 += xv * xv;
  }
  *se = se_of(s, s2, N);
  return s / N;
}

static void print_mask(const double *R) { printf("["); for (int k = 0; k < 169; k++) printf("%d%s", R[k] >= 0.5, k < 168 ? "," : ""); printf("]"); }
static void print_vals(const double *V, int prec) { printf("["); for (int k = 0; k < 169; k++) printf(prec == 2 ? "%.2f%s" : "%.3f%s", V[k], k < 168 ? "," : ""); printf("]"); }
static double combo_share(const double *R) { int c = 0; for (int k = 0; k < 169; k++) if (R[k] >= 0.5) c += KCOUNT[k]; return 100.0 * c / 1326; }

static const char *TYPE_NAME[] = { "other", "sb", "bb" };

static void solve_seat(int P, int behind, double stack, long N, int R, u64 seed, int first) {
  Seat st = seat_for(P, behind);
  double open[169], call[MAXOP][169], oev[169], ose[169], cev[169], cse[169];
  int obr[169], cbr[MAXOP][169];
  for (int k = 0; k < 169; k++) { open[k] = 1; for (int i = 0; i < MAXOP; i++) call[i][k] = 1; }
  u64 base = mix(seed ^ mix((u64)P * 1000003ULL + (u64)behind * 1009ULL + (u64)(stack * 16)));
  for (int r = 1; r <= R; r++) {
    /* Each defender best-responds to the opener's average range and the later defenders' average calls. */
    for (int i = 0; i < behind; i++) {
      #pragma omp parallel for schedule(dynamic)
      for (int k = 0; k < 169; k++) cev[k] = play_ev(i, k, &st, open, call, stack, N, mix(base ^ mix((u64)r * 7919ULL + (u64)i * 131ULL + k)), &cse[k]);
      for (int k = 0; k < 169; k++) cbr[i][k] = cev[k] > 0;
    }
    /* The opener best-responds to the defenders' average calls. */
    #pragma omp parallel for schedule(dynamic)
    for (int k = 0; k < 169; k++) oev[k] = play_ev(-1, k, &st, open, call, stack, N, mix(base ^ mix((u64)r * 104729ULL + k + 500)), &ose[k]);
    for (int k = 0; k < 169; k++) {
      obr[k] = oev[k] > 0; open[k] += (obr[k] - open[k]) * 2 / (r + 2);
      for (int i = 0; i < behind; i++) call[i][k] += (cbr[i][k] - call[i][k]) * 2 / (r + 2);
    }
  }
  int agree = 0; for (int k = 0; k < 169; k++) agree += obr[k] == (open[k] >= 0.5);
  double pfold = 1; for (int i = 0; i < behind; i++) pfold *= 1 - combo_share(call[i]) / 100;
  printf("%s{\"behind\":%d,\"opener_posted\":%.1f,\"open_share\":%.1f,\"last_round_agrees\":%d,\"everyone_folds\":%.1f,\"open\":",
         first ? "" : ",", behind, st.posted, combo_share(open), agree, 100 * pfold);
  print_mask(open);
  printf(",\"open_ev\":"); print_vals(oev, 2); printf(",\"open_ev_se\":"); print_vals(ose, 3);
  printf(",\"defenders\":[");
  for (int i = 0; i < behind; i++) {
    printf("%s{\"seat\":\"%s\",\"call_share\":%.1f,\"call\":", i ? "," : "", TYPE_NAME[st.type[i]], combo_share(call[i]));
    print_mask(call[i]); printf("}");
  }
  printf("]}");
  fflush(stdout);
}

static int parse_stacks(const char *s, double *out) {
  int n = 0; const char *p = s;
  while (*p && n < MAXSTACKS) {
    char *e; errno = 0; long v = strtol(p, &e, 10);
    if (errno || e == p || v < 2 || v > 200) break;
    out[n++] = (double)v; p = e;
    if (*p == ',') p++; else if (*p) break;
  }
  if (!n || *p) { fprintf(stderr, "--stacks needs up to %d whole numbers of big blinds from 2 to 200, like 10,20; got '%s'\n", MAXSTACKS, s); exit(2); }
  return n;
}

int main(int argc, char **argv) {
  long N = 4000, R = 60; u64 seed = 88172645463325252ULL; double stacks[MAXSTACKS] = { 10, 20 }; int ns = 2, only_players = 0;
  for (int i = 1; i < argc; i++) {
    if (!strcmp(argv[i], "--trials") && i + 1 < argc) N = parse_trials("--trials", argv[++i]);
    else if (!strcmp(argv[i], "--rounds") && i + 1 < argc) R = parse_trials("--rounds", argv[++i]);
    else if (!strcmp(argv[i], "--seed") && i + 1 < argc) seed = parse_seed(argv[++i]);
    else if (!strcmp(argv[i], "--stacks") && i + 1 < argc) ns = parse_stacks(argv[++i], stacks);
    else if (!strcmp(argv[i], "--holdem")) NCARDS = 7;
    else if (!strcmp(argv[i], "--players") && i + 1 < argc) only_players = parse_players(argv[++i]);
    else { fprintf(stderr, "usage: %s [--trials N] [--rounds R] [--seed S] [--stacks 10,20] [--players P] [--holdem]\n", argv[0]); return 2; }
  }
  if (R > 1000) { fprintf(stderr, "--rounds must be at most 1000\n"); return 2; }
  build_combos();
  if (NCOMB != 1326) { fprintf(stderr, "combo table broken\n"); return 1; }
  printf("{\"meta\":{\"model\":\"push-or-fold\",\"game\":\"%s\",", NCARDS == 8 ? "holdem_plus" : "holdem");
  printf("\"seed\":\"%llu\",\"trials\":%ld,\"rounds\":%ld,\"made_by\":\"sim/fold_equity.c\"},\"stacks\":{",
         (unsigned long long)seed, N, R);
  for (int si = 0; si < ns; si++) {
    printf("%s\"%d\":{", si ? "," : "", (int)stacks[si]);
    for (int P = 2; P <= 10; P++) {
      if (only_players && P != only_players) continue;
      printf("%s\"%d\":[", (only_players ? P > only_players : P > 2) ? "," : "", P);
      for (int behind = P - 1; behind >= 1; behind--) solve_seat(P, behind, stacks[si], N, (int)R, seed, behind == P - 1);
      printf("]");
    }
    printf("}");
  }
  printf("}}\n");
  return 0;
}
