/* Audit round A3 (ledger S21) evidence program: an independent heads-up push-or-fold solver for Hold'em Plus.
 * Shares no code with sim/. Own evaluator (rank histogram plus suit masks, written for this audit), own random
 * numbers (splitmix64), and a different method: first a 169x169 all-in equity table by simulation, then fictitious
 * play on that fixed table, with exact card-removal weights. Small blind moves in or folds, big blind calls or folds.
 * Build and run:  gcc -O2 -fopenmp -o /tmp/hupf tools/audit_a3/heads_up_push_fold.c -lm && /tmp/hupf [deals per matchup]
 */
#include <stdio.h>
#include <stdlib.h>
#include <stdint.h>
#include <string.h>
typedef uint64_t u64;
static u64 next(u64 *s) { u64 z = (*s += 0x9E3779B97F4A7C15ULL); z = (z ^ (z >> 30)) * 0xBF58476D1CE4E5B9ULL; z = (z ^ (z >> 27)) * 0x94D049BB133111EBULL; return z ^ (z >> 31); }
static int straight(int m) { m = (m << 1) | (m >> 12 & 1); int r = m & m >> 1 & m >> 2 & m >> 3 & m >> 4; return r ? 32 - __builtin_clz(r) : 0; }
static int top(int m) { return 31 - __builtin_clz(m); }
static int best(int m, int k) { int v = 0; while (k--) { v *= 16; if (m) { int t = top(m); v += t + 1; m ^= 1 << t; } } return v; }
/* cards are suit*13 + rank */
static int value(const int *c, int n) {
  int suit[4] = {0}, one, two = 0, three = 0, four = 0; one = 0;
  for (int i = 0; i < n; i++) { int b = 1 << c[i] % 13; suit[c[i] / 13] |= b; four |= three & b; three |= two & b; two |= one & b; one |= b; }
  int fl = 0; for (int s = 0; s < 4; s++) if (__builtin_popcount(suit[s]) >= 5) fl = suit[s];
  const int U = 1 << 24;
  if (fl && straight(fl)) return 8 * U + straight(fl);
  if (four) { int q = top(four); return 7 * U + q * 16 + best(one & ~(1 << q), 1); }
  if (three) { int t = top(three), p = two & ~(1 << t); if (p) return 6 * U + t * 16 + top(p); }
  if (fl) return 5 * U + best(fl, 5);
  if (straight(one)) return 4 * U + straight(one);
  if (three) { int t = top(three); return 3 * U + t * 256 + best(one & ~(1 << t), 2); }
  if (__builtin_popcount(two) >= 2) { int a = top(two), b = top(two ^ 1 << a); return 2 * U + a * 256 + b * 16 + best(one & ~(1 << a | 1 << b), 1); }
  if (two) { int p = top(two); return U + p * 4096 + best(one & ~(1 << p), 3); }
  return best(one, 5);
}
static int A[1326], B[1326], K[1326], first[170], ids[1326];
static double eq[169][169], w[169][169];
int main(int argc, char **argv) {
  long deals = argc > 1 ? atol(argv[1]) : 40000; int n = 0, cnt[169] = {0};
  for (int a = 0; a < 52; a++) for (int b = a + 1; b < 52; b++) {
    int ra = a % 13, rb = b % 13, hi = ra > rb ? ra : rb, lo = ra + rb - hi;
    A[n] = a; B[n] = b; K[n] = a / 13 == b / 13 ? (12 - hi) * 13 + 12 - lo : (12 - lo) * 13 + 12 - hi; cnt[K[n]]++; n++; }
  for (int k = 0, at = 0; k < 169; k++) { first[k] = at; for (int i = 0; i < n; i++) if (K[i] == k) ids[at++] = i; }
  for (int i = 0; i < n; i++) for (int j = 0; j < n; j++) if (A[i] != A[j] && A[i] != B[j] && B[i] != A[j] && B[i] != B[j]) w[K[i]][K[j]]++;
  for (int cards = 7; cards <= 8; cards++) {
    #pragma omp parallel for schedule(dynamic)
    for (int x = 0; x < 169; x++) for (int y = 0; y <= x; y++) {
      u64 s = 1000003ULL * (x * 169 + y) + cards; double won = 0;
      for (long d = 0; d < deals; d++) {
        int p, q; do { p = ids[first[x] + next(&s) % cnt[x]]; q = ids[first[y] + next(&s) % cnt[y]]; } while (A[p] == A[q] || A[p] == B[q] || B[p] == A[q] || B[p] == B[q]);
        u64 used = 1ULL << A[p] | 1ULL << B[p] | 1ULL << A[q] | 1ULL << B[q]; int e[7];
        for (int i = 0; i < 7; i++) { int c; do c = next(&s) % 52; while (used >> c & 1); used |= 1ULL << c; e[i] = c; }
        int h[8] = { A[p], B[p], e[0], e[1], e[2], e[3], e[4], e[5] }, o[8] = { A[q], B[q], e[0], e[1], e[2], e[3], e[4], e[6] };
        int u = value(h, cards), v = value(o, cards); won += u > v ? 1 : u == v ? .5 : 0;
      }
      eq[x][y] = won / deals; eq[y][x] = 1 - eq[x][y];
    }
    for (int stack = 10; stack <= 20; stack += 10) {
      double push[169], call[169], ev[169], gain = 0; for (int k = 0; k < 169; k++) push[k] = call[k] = 1;
      for (int r = 1; r <= 4000; r++) {
        for (int y = 0; y < 169; y++) { double v = 0; for (int x = 0; x < 169; x++) v += w[y][x] * push[x] * (eq[y][x] * 2 * stack - stack + 1); call[y] += ((v > 0) - call[y]) * 2 / (r + 2.); }
        for (int x = 0; x < 169; x++) { double v = 0; for (int y = 0; y < 169; y++) v += w[x][y] * (call[y] * (eq[x][y] * 2 * stack - stack + .5) + (1 - call[y]) * 1.5); ev[x] = v / 1225; push[x] += ((v > 0) - push[x]) * 2 / (r + 2.); }
      }
      double ps = 0, cs = 0; for (int k = 0; k < 169; k++) { ps += push[k] * cnt[k]; cs += call[k] * cnt[k]; gain += cnt[k] * ((ev[k] > 0 ? ev[k] : 0) - push[k] * ev[k]); }
      printf("%s %2d big blinds: small blind moves in %.1f%%, big blind calls %.1f%%  (small blind could gain %.4f bb by deviating)\n", cards == 7 ? "Hold'em     " : "Hold'em Plus", stack, ps / 13.26, cs / 13.26, gain / 1326);
    }
  }
  return 0;
}
