/* Hill 1948 associated plasticity with linear isotropic hardening.
 * The CalculiX ABAQUSNL adapter supplies corotated logarithmic strain and
 * consumes corotated Cauchy stress. Shear strain components are engineering strains.
 */

#include <math.h>
#include <string.h>

enum { components = 6, property_count = 7, state_count = 7 };

typedef double Vector[components];
typedef double Matrix[components][components];

static void multiply(const Matrix a, const Vector b, Vector out)
{
    for (int i = 0; i < components; ++i) {
        out[i] = 0.;
        for (int j = 0; j < components; ++j)
            out[i] += a[i][j] * b[j];
    }
}

static double dot(const Vector a, const Vector b)
{
    double sum = 0.;
    for (int i = 0; i < components; ++i)
        sum += a[i] * b[i];
    return sum;
}

static void elastic_matrix(double young, double poisson, Matrix elastic)
{
    const double shear = young / (2. * (1. + poisson));
    const double lambda = 2. * shear * poisson / (1. - 2. * poisson);
    for (int i = 0; i < 3; ++i) {
        for (int j = 0; j < 3; ++j)
            elastic[i][j] = lambda;
        elastic[i][i] += 2. * shear;
        elastic[i + 3][i + 3] = shear;
    }
}

static void yield_matrix(const double r0, const double r45, const double r90, Matrix hill)
{
    const double h = r0 / (1. + r0);
    const double g = 1. / (1. + r0);
    const double f = h / r90;
    const double n = (r0 + r90) * (1. + 2. * r45) / (2. * r90 * (1. + r0));
    hill[0][0] = g + h;
    hill[1][1] = f + h;
    hill[2][2] = f + g;
    hill[0][1] = hill[1][0] = -h;
    hill[0][2] = hill[2][0] = -g;
    hill[1][2] = hill[2][1] = -f;
    hill[3][3] = 2. * n;
    hill[4][4] = hill[5][5] = 3.;
}

static void inverse_return_matrix(const Matrix elastic_hill, double multiplier, Matrix inverse)
{
    /* Normal components form a symmetric positive definite block. Pure shears are uncoupled. */
    double normal[3][6] = {{0.}};
    for (int i = 0; i < 3; ++i) {
        for (int j = 0; j < 3; ++j)
            normal[i][j] = (i == j) + multiplier * elastic_hill[i][j];
        normal[i][i + 3] = 1.;
        inverse[i + 3][i + 3] = 1. / (1. + multiplier * elastic_hill[i + 3][i + 3]);
    }
    for (int i = 0; i < 3; ++i) {
        double diagonal = normal[i][i];
        for (int j = i; j < 6; ++j)
            normal[i][j] /= diagonal;
        for (int row = 0; row < 3; ++row) {
            if (row == i)
                continue;
            double factor = normal[row][i];
            for (int j = i; j < 6; ++j)
                normal[row][j] -= factor * normal[i][j];
        }
    }
    for (int i = 0; i < 3; ++i)
        for (int j = 0; j < 3; ++j)
            inverse[i][j] = normal[i][j + 3];
}

static double residual(const Matrix elastic_hill, const Matrix hill, const Vector trial,
                       const double gamma, const double prior_yield, const double hardening,
                       Matrix inverse, Vector stress, Vector gradient, Vector rate)
{
    const double threshold = prior_yield + hardening * gamma;
    inverse_return_matrix(elastic_hill, gamma / threshold, inverse);
    multiply(inverse, trial, stress);
    multiply(hill, stress, gradient);
    const double equivalent = sqrt(fmax(0., dot(gradient, stress)));
    Vector correction;
    multiply(elastic_hill, stress, correction);
    multiply(inverse, correction, rate);
    for (int i = 0; i < components; ++i) {
        gradient[i] = equivalent > 0. ? gradient[i] / equivalent : 0.;
        rate[i] *= -prior_yield / (threshold * threshold);
    }
    return equivalent - threshold;
}

/* Properties are E, nu, reference yield, isotropic hardening, R0, R45 and R90.
 * State is equivalent plastic strain followed by six plastic strain components.
 * The tangent is returned in Fortran column-major order.
 */
int sheet_hill48_update(const double props[property_count], const double strain[components],
                        double state[state_count], double stress[components], double tangent[36])
{
    for (int i = 0; i < property_count; ++i)
        if (!isfinite(props[i]))
            return 0;
    if (props[0] <= 0. || props[1] <= -1. || props[1] >= 0.5 || props[2] <= 0. ||
        props[3] < 0. || props[4] <= 0. || props[5] <= 0. || props[6] <= 0. || state[0] < 0.)
        return 0;

    Matrix elastic = {{0.}}, hill = {{0.}}, elastic_hill = {{0.}}, inverse = {{0.}};
    Vector mechanical, trial, gradient, rate;
    elastic_matrix(props[0], props[1], elastic);
    yield_matrix(props[4], props[5], props[6], hill);
    for (int i = 0; i < components; ++i) {
        mechanical[i] = strain[i] - state[i + 1];
        for (int j = 0; j < components; ++j)
            for (int k = 0; k < components; ++k)
                elastic_hill[i][j] += elastic[i][k] * hill[k][j];
    }
    multiply(elastic, mechanical, trial);
    const double hardening = props[3];
    const double prior_yield = props[2] + hardening * state[0];
    const double trial_error = residual(elastic_hill, hill, trial, 0., prior_yield, hardening,
                                        inverse, stress, gradient, rate);
    if (trial_error <= 1.e-10 * prior_yield) {
        for (int i = 0; i < components; ++i)
            for (int j = 0; j < components; ++j)
                tangent[i + components * j] = elastic[i][j];
        return 1;
    }

    double lower = 0., upper = fmax(1.e-8, trial_error / props[0]);
    for (int i = 0; i < 60; ++i) {
        double error = residual(elastic_hill, hill, trial, upper, prior_yield, hardening,
                                inverse, stress, gradient, rate);
        if (error <= 0.)
            break;
        if (i == 59 || !isfinite(error))
            return 0;
        upper *= 2.;
    }
    double gamma = (upper + lower) / 2.;
    for (int i = 0; i < 50; ++i) {
        double error = residual(elastic_hill, hill, trial, gamma, prior_yield, hardening,
                                inverse, stress, gradient, rate);
        if (fabs(error) <= 1.e-10 * prior_yield)
            break;
        if (i == 49 || !isfinite(error))
            return 0;
        if (error > 0.)
            lower = gamma;
        else
            upper = gamma;
        double candidate = gamma - error / (dot(gradient, rate) - hardening);
        gamma = candidate > lower && candidate < upper ? candidate : (lower + upper) / 2.;
    }

    const double denominator = hardening - dot(gradient, rate);
    for (int j = 0; j < components; ++j) {
        Vector column;
        for (int i = 0; i < components; ++i) {
            column[i] = 0.;
            for (int k = 0; k < components; ++k)
                column[i] += inverse[i][k] * elastic[k][j];
        }
        double gamma_derivative = dot(gradient, column) / denominator;
        for (int i = 0; i < components; ++i)
            tangent[i + components * j] = column[i] + rate[i] * gamma_derivative;
    }
    state[0] += gamma;
    for (int i = 0; i < components; ++i)
        state[i + 1] += gamma * gradient[i];
    return 1;
}

void HILL48(double *stress, double *state, double *tangent, double *sse, double *spd,
            double *scd, double *rpl, double *ddsddt, double *drplde, double *drpldt,
            const double *start, const double *increment, const double *time, const double *dtime,
            const double *temp, const double *dtemp, const double *predef, const double *dpred,
            const char *material, const int *ndi, const int *nshr, const int *ntens, const int *nstate,
            const double *props, const int *nprops, const double *coords, const double *drot,
            double *pnewdt, const double *celent, const double *dfgrd0, const double *dfgrd1,
            const int *element, const int *point, const int *layer, const int *kspt, const int *step,
            int *iteration, const int material_length)
{
    /* CalculiX can reserve extra state slots for a model containing contact. */
    if (*ntens != components || *nstate < state_count || *nprops != property_count + 1 ||
        (props[property_count] != 0. && props[property_count] != 1.)) {
        *pnewdt = 0.25;
        return;
    }
    int order[components] = {0, 1, 2, 3, 4, 5};
    int sign[components] = {1, 1, 1, 1, 1, 1};
    if (props[property_count] == 1.) {
        /* Map the corotated global components to a roll along Y. */
        order[0] = 1; order[1] = 0; order[4] = 5; order[5] = 4;
        sign[3] = -1; sign[5] = -1;
    }
    Vector strain, local_stress;
    double local_tangent[36];
    for (int i = 0; i < components; ++i)
        strain[i] = sign[i] * (start[order[i]] + increment[order[i]]);
    if (!sheet_hill48_update(props, strain, state, local_stress, local_tangent)) {
        *pnewdt = 0.25;
        return;
    }
    for (int i = 0; i < components; ++i) {
        stress[order[i]] = sign[i] * local_stress[i];
        for (int j = 0; j < components; ++j)
            tangent[order[i] + components * order[j]] = sign[i] * sign[j] * local_tangent[i + components * j];
    }
    *sse = *spd = *scd = *rpl = *drpldt = 0.;
    memset(ddsddt, 0, sizeof(Vector));
    memset(drplde, 0, sizeof(Vector));
}
