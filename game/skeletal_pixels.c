#include <math.h>
#include <stdint.h>
#include <stddef.h>

#ifdef _WIN32
#define EXPORT __declspec(dllexport)
#else
#define EXPORT
#endif

static double edge(const double *a, const double *b, double x, double y) {
    return (b[0] - a[0]) * (y - a[1]) - (b[1] - a[1]) * (x - a[0]);
}

static int top_left(const double *a, const double *b) {
    return b[1] < a[1] || (b[1] == a[1] && b[0] > a[0]);
}

static uint8_t byte(double value) {
    value = fmin(255.0, fmax(0.0, value));
    const int whole = (int)value;
    const double fraction = value - whole;
    return (uint8_t)(whole + (fraction > 0.5 || (fraction == 0.5 && whole % 2)));
}

EXPORT void skeletal_triangle_v2(
    uint8_t *dst, int pitch, int channels, const int *clip,
    const uint8_t *tex, int width, int height, int pma, int additive,
    const double *points, const double *attributes
) {
    const double *a = points, *b = points + 2, *c = points + 4;
    const double *va = attributes, *vb = attributes + 10, *vc = attributes + 20;
    double area = edge(a, b, c[0], c[1]);
    if (area == 0) return;
    if (area < 0) {
        const double *swap = b;
        b = c;
        c = swap;
        swap = vb;
        vb = vc;
        vc = swap;
        area = -area;
    }
    const int left = (int)fmin(clip[2], fmax(clip[0], floor(fmin(a[0], fmin(b[0], c[0])))));
    const int top = (int)fmin(clip[3], fmax(clip[1], floor(fmin(a[1], fmin(b[1], c[1])))));
    const int right = (int)fmax(clip[0], fmin(clip[2], ceil(fmax(a[0], fmax(b[0], c[0])))));
    const int bottom = (int)fmax(clip[1], fmin(clip[3], ceil(fmax(a[1], fmax(b[1], c[1])))));
    const int include_a = top_left(b, c), include_b = top_left(c, a), include_c = top_left(a, b);
    for (int y = top; y < bottom; ++y) {
        for (int x = left; x < right; ++x) {
            const double ea = edge(b, c, x + 0.5, y + 0.5);
            const double eb = edge(c, a, x + 0.5, y + 0.5);
            const double ec = edge(a, b, x + 0.5, y + 0.5);
            if (ea < 0 || (ea == 0 && !include_a) ||
                eb < 0 || (eb == 0 && !include_b) ||
                ec < 0 || (ec == 0 && !include_c)) continue;
            const double wa = ea / area, wb = eb / area, wc = ec / area;
            double v[10];
            for (int i = 0; i < 10; ++i)
                v[i] = wa * va[i] + wb * vb[i] + wc * vc[i];
            const int u = (int)fmin(width - 1, fmax(0, v[0] * width));
            const int t = (int)fmin(height - 1, fmax(0, v[1] * height));
            const uint8_t *pixel = tex + ((size_t)t * width + u) * 4;
            const double alpha = pixel[3] * v[5] / 255.0;
            if (alpha <= 0) continue;
            const double divisor = pma ? pixel[3] : 255;
            uint8_t *out = dst + (size_t)(y - clip[1]) * pitch + (x - clip[0]) * channels;
            const double background_alpha = channels == 4 ? out[3] / 255.0 : 1;
            const double retain = (additive ? 1 : 1 - alpha) * background_alpha;
            const double output_alpha = alpha + (1 - alpha) * background_alpha;
            for (int i = 0; i < 3; ++i) {
                const double base = fmin(1, pixel[i] / divisor);
                const double lit = base * v[i + 2] + (1 - base) * v[i + 6] * v[9];
                out[i] = byte((lit * alpha * 255 + out[i] * retain) / output_alpha);
            }
            if (channels == 4) out[3] = byte(output_alpha * 255);
        }
    }
}
