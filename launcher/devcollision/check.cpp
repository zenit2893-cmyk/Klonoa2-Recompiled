#include "hmp.hpp"
#include "lab.hpp"
#include <cassert>
#include <chrono>
#include <cstdio>
#include <initializer_list>

constexpr unsigned base = 0x800000;
static uint8_t ram[33554432];
template <class T> void put(unsigned offset, T val) {
  std::memcpy(ram + base + offset, &val, sizeof(val));
}
template <class T> T at(unsigned offset) {
  return klhmp::get<T>(ram, base + offset);
}
static klhmp::Hit cast(klhmp::Vec a, klhmp::Vec b) {
  klhmp::Hit result;
  unsigned count = 0;
  assert(klhmp::trace(ram, a, b, count, result));
  if (result.distance < 65535.f) {
    const float *p = result.normal;
    klhmp::Vec n{p[0], p[1], p[2]};
    assert(p[3] == 0.f && std::abs(n.dot(n) - 1.) < 1.e-5 && n.dot(b - a) > 0.);
  }
  return result;
}

static void synthetic() {
  // One XZ column, one height run, two triangles sharing a diagonal.
  put(12, 0x10001u);
  put(16, 1u);
  put(20, 128u);
  put(24, 256u);
  put(28, 1u);
  put(36, 40u);
  put(40, 1u);
  put(44, 0x10000u);
  put(48, 1u);
  put(52, 64u);
  put(68, 32.f);
  put(72, 20.f);
  put(76, 32.f);
  put(80, 0x69040001u);
  const int16_t strip[] = {-512, 0, -512, -512, 0, 512,
                           512,  0, -512, 512,  0, 512};
  std::memcpy(ram + base + 84, strip, sizeof(strip));
  put(116, 160u);
  put(160, 0x123456u);
  for (double x : {12., 32., 52.}) {
    auto hit = cast({x, 0, 32}, {x, 60, 32});
    assert(hit.distance == 20 && hit.length == 60 && hit.material == 0x123456u);
    assert(hit.normal[1] == 1);
  }
  // Back faces and openings are still passable.
  assert(cast({32, 60, 32}, {32, 0, 32}).distance == 65535.f);
  assert(cast({80, 0, 32}, {80, 60, 32}).distance == 65535.f);
  // The guest clips the returned distance only for segment queries.
  auto beyond = cast({32, 0, 32}, {32, 12, 32});
  assert(!beyond.onSegment() && beyond.distance == 20);
  assert(cast({32, 0, 32}, {32, 20, 32}).onSegment());
  // The right edge of a strip is at X=128. The cell on the right is
  // empty. A vertical ray exactly on the seam must still find the floor.
  put(68, 96.f);
  assert(cast({128, 0, 32}, {128, 60, 32}).distance == 20);
  assert(!cast({128.01, 0, 32}, {128.01, 60, 32}).onSegment());
  // End exactly on the same edge from the empty cell, then stop short.
  auto edge = cast({129, 19, 32}, {128, 20, 32});
  assert(edge.onSegment() && edge.distance == std::sqrt(2.f));
  assert(!cast({129, 19, 32}, {128.01, 19.99, 32}).onSegment());
  assert(!cast({129, 21, 32}, {128, 20, 32}).onSegment());
  // An EE float endpoint rounded from the 32-unit normalized probe
  // misses this exact edge if used to reconstruct the direction.
  klhmp::Vec origin{127, 12, 32}, direction{1, 8, 0};
  float scale = 32.f / std::sqrt(65.f);
  klhmp::Vec endpoint{127.f + scale, 12.f + 8.f * scale, 32};
  unsigned probes = 0;
  assert(!cast(origin, endpoint).onSegment());
  assert(klhmp::trace(ram, origin, endpoint, probes, edge, &direction));
  assert(edge.onSegment() && edge.distance == std::sqrt(65.f));
  put(68, 32.f);
  unsigned count = 99;
  assert(klhmp::trace(ram, {32, 0, 32}, {32, 0, 32}, count, beyond));
  assert(!count && beyond.distance == 65535.f && !beyond.material);
  put(52, 0xfffffff0u);
  klhmp::Hit result;
  assert(!klhmp::trace(ram, {32, 0, 32}, {32, 12, 32}, count, result));
}

static void commands() {
  auto set = [](unsigned addr, unsigned val) {
    std::memcpy(ram + addr, &val, 4);
  };
  auto read = [](unsigned addr) { return klhmp::get<unsigned>(ram, addr); };
  auto cmd = [](unsigned seq, unsigned op, unsigned value) {
    FILE *f = std::fopen("lab.cmd", "wb");
    assert(f && std::fprintf(f, "%u %u %u\n", seq, op, value) > 0);
    std::fclose(f);
  };
  auto ticks = [&](unsigned n) {
    for (unsigned i = 0; i < n; ++i) {
      set(0x377bec, read(0x377bec) + 1);
      ps2lab::tick(ram);
    }
  };
  set(0x380280, 1);
  set(0x380284, 2);
  set(0x377be4, 0x1e00);
  set(0x377f6c, 0x400000);
  cmd(1, 1, 0x0300);
  ticks(4);
  assert(!read(0x377f34) && !read(0x377fe8));
  cmd(2, 1, 0x0200);
  ticks(25);
  assert(!read(0x377f34));
  ticks(1);
  assert(read(0x377f34) == 0x0200);
  set(0x377be4, 0x0200);
  set(0x377f34, 0);
  set(0x377bec, 0);
  ps2lab::ray(2, 5, 1);
  ps2lab::tick(ram);
  assert(!read(0x377fe8) && !ps2lab::hits && !ps2lab::rays);
  ticks(1);
  assert(read(0x377fe8) == 3);
  cmd(3, 3, 0);
  ticks(16);
  assert(!read(0x377fe8));
  set(0x377bec, 0);
  ps2lab::tick(ram);
  ticks(10);
  assert(!read(0x377fe8));
  cmd(4, 1, 0x1300);
  ticks(20);
  assert(read(0x377f34) == 0x1300);
  set(0x377be4, 0x1300);
  set(0x377f34, 0);
  set(0x377bec, 0);
  ticks(4);
  assert(read(0x377fe8) == 1);
  cmd(5, 4, 0);
  ticks(4);
  assert(ps2lab::stopRequested);
}

#ifdef KL_CHECK_DISC
#include "hlzdeco.c"
static uint8_t compressed[2097152];
static HLZWork work;
static unsigned areas = 0, cells = 0, hits = 0;
static unsigned edgeProbes = 0, missedEdges = 0;
static double nanos = 0;
static unsigned word(FILE *file, unsigned offset) {
  unsigned v;
  assert(std::fseek(file, offset, SEEK_SET) == 0 &&
         std::fread(&v, 4, 1, file) == 1);
  return v;
}
static void probeEdge(float x, float y, float z, unsigned height,
                      double dx, double dz) {
  // Locate the floor along a column boundary, then approach it diagonally.
  // An extended cast hitting the exact endpoint is a witness that the
  // shorter, closed segment must also register contact.
  auto floor = cast({x, y, z}, {x, y + double(height), z});
  if (!floor.onSegment())
    return;
  float target = y + floor.distance;
  if (target < y + 1. || target > y + double(height) - 1.)
    return;
  ++edgeProbes;
  klhmp::Vec origin{x + dx, target - 1., z + dz};
  if (!cast(origin, {x, target, z}).onSegment() &&
      cast(origin, {x - dx, target + 1., z - dz}).distance == std::sqrt(2.f))
    ++missedEdges;
}

static void probe(double x, double y, double z, unsigned height, unsigned width = 0) {
  auto t = std::chrono::steady_clock::now();
  auto hit = cast({x, y, z}, {x, y + height - .01, z});
  nanos += std::chrono::duration<double, std::nano>(
               std::chrono::steady_clock::now() - t)
               .count();
  ++cells;
  if (hit.distance < hit.length)
    ++hits;
  if (width) {
    probeEdge(float(x + width * .5), float(y), float(z), height, 1., 0.);
    probeEdge(float(x), float(y), float(z + width * .5), height, 0., 1.);
  }
}

static void test_area(FILE *data, unsigned id, unsigned src) {
  unsigned where = word(data, src + 16);
  unsigned size = word(data, src + 20) - where;
  assert(size < sizeof(compressed));
  assert(std::fseek(data, src + where, SEEK_SET) == 0);
  assert(std::fread(compressed, 1, size, data) == size);
  assert(HLZDecode(compressed, ram + base, &work) > ram + base);
  std::memcpy(ram + 0x377be4, &id, 4);
  ++areas;
  if (id == 0x0200) {
    auto hit = cast({-1472.968, -124.75, 447.18}, {-1472.968, -84.75, 447.18});
    assert(hit.distance == 32.f && hit.normal[1] == 1.f &&
           hit.material == 0xffffffu);
  }
  if (id == 0x0202) {
    auto edge = cast({1649, 2047, 0}, {1648, 2048, 0});
    assert(edge.onSegment() && edge.distance == std::sqrt(2.f));
    assert(edge.material == 0xffff00u);
    assert(!cast({1649, 2047, 0}, {1648.01, 2047.99, 0}).onSegment());
  }
  if (id == 0x0100)
    assert(
        cast({-2693.93, -352, 3366.88}, {-2693.93, -302, 3366.88}).distance ==
        32.f);
  if (id == 0x0600)
    assert(
        cast({-889.758, -2200, -653.966}, {-889.758, 100, -653.966}).distance ==
        2120.f);
  if (id == 0x1000)
    assert(
        cast({-655.752, -100, -194.567}, {-655.752, 150, -194.567}).distance ==
        52.f);
  if (id == 0x0b0b) {
    for (int i = 0; i < 50; ++i)
      probe(-240 + (i / 2 % 5) * 128, (i & 1) ? -80 : -336,
            -240 + (i / 10) * 128, 256);
    return;
  }
  const unsigned w = at<unsigned>(20), h = at<unsigned>(24);
  for (unsigned i = 0; i < at<unsigned>(28); ++i) {
    unsigned index = 32 + i * 8;
    double x = at<float>(0) + (at<uint16_t>(index + 2) + .5) * w;
    double z = at<float>(8) + (at<uint16_t>(index) + .5) * w;
    unsigned addr = at<unsigned>(index + 4);
    for (unsigned j = 0; j < at<unsigned>(addr); ++j) {
      unsigned y0 = at<uint16_t>(addr + 4 + j * 4),
               n = at<uint16_t>(addr + 6 + j * 4);
      for (unsigned k = 0; k < n; ++k)
        probe(x, at<float>(4) + double(y0 + k) * h, z, h, w);
    }
  }
}

static void pal() {
  FILE *head = std::fopen("HEADPACK.BIN", "rb");
  FILE *data = std::fopen("KLDATA1.BIN", "rb");
  assert(head && data);
  auto entry = [data](unsigned a, unsigned i) {
    return a + word(data, a + 4 * i);
  };
  for (unsigned i = 1; i <= 27; ++i) {
    unsigned archive = word(head, 0x44 + (i * 2 + 1) * 8) * 2048;
    unsigned pack = entry(archive, 1);
    if (word(data, pack) != 3)
      continue;
    unsigned top = entry(pack, 1);
    for (unsigned j = 1; j < word(data, top); ++j)
      test_area(data, i * 256 + j - 1, entry(top, j + 1));
  }
  std::fclose(head);
  std::fclose(data);
  std::printf("PAL areas=%u probes=%u hits=%u average_ns=%.2f\n", areas, cells,
              hits, nanos / cells);
  assert(areas == 161 && cells == 361321 && hits == 69490);
  std::printf("PAL edge probes=%u missed=%u\n", edgeProbes, missedEdges);
  assert(edgeProbes == 134807 && missedEdges == 0);
}
#endif

int main(int argc, char **argv) {
  std::memcpy(ram + 0x654ffc, &base, 4);
#ifdef KL_CHECK_DISC
  if (argc == 2 && !std::strcmp(argv[1], "--pal")) {
    pal();
    return 0;
  }
#endif
  synthetic();
  commands();
  std::puts("HMP and Dev commands OK");
}
