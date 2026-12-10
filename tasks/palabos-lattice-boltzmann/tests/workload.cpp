/* AccelBench Palabos 2.3.0 application driver.
 * This file is part of the editable application tree in the benchmark.
 */
#include "palabos2D.h"
#include "palabos2D.hh"
#include <cmath>
#include <fstream>
#include <iomanip>
#include <iostream>
#include <stdexcept>
#include <string>

using namespace plb;
using namespace plb::descriptors;
typedef double T;
#define DESCRIPTOR D2Q9Descriptor

struct Parameters {
    std::string family, output;
    plint nx, ny, steps;
    T omega, amplitude, phase, lid;
};

static Parameters parse(int argc, char **argv) {
    if (argc != 10) throw std::runtime_error("usage: FAMILY NX NY STEPS OMEGA AMPLITUDE PHASE LID OUTPUT");
    Parameters p{argv[1], argv[9], (plint)std::stol(argv[2]), (plint)std::stol(argv[3]),
                 (plint)std::stol(argv[4]), std::stod(argv[5]), std::stod(argv[6]),
                 std::stod(argv[7]), std::stod(argv[8])};
    if ((p.family != "cavity" && p.family != "shear") || p.nx < 16 || p.ny < 16 ||
        p.nx > 768 || p.ny > 768 || p.steps < 1 || p.steps > 20000 ||
        p.omega <= 0.05 || p.omega >= 1.95 || std::abs(p.amplitude) > .08 ||
        std::abs(p.lid) > .08) throw std::runtime_error("invalid parameters");
    return p;
}

static void initialize(MultiBlockLattice2D<T,DESCRIPTOR>& lattice,
                       OnLatticeBoundaryCondition2D<T,DESCRIPTOR>*& boundary,
                       Parameters const& p) {
    if (p.family == "cavity") {
        boundary = createLocalBoundaryCondition2D<T,DESCRIPTOR>();
        boundary->setVelocityConditionOnBlockBoundaries(lattice);
        setBoundaryVelocity(lattice, lattice.getBoundingBox(), Array<T,2>((T)0.,(T)0.));
        initializeAtEquilibrium(lattice, lattice.getBoundingBox(), (T)1., Array<T,2>((T)0.,(T)0.));
        setBoundaryVelocity(lattice, Box2D(1,p.nx-2,p.ny-1,p.ny-1), Array<T,2>(p.lid,(T)0.));
        initializeAtEquilibrium(lattice, Box2D(1,p.nx-2,p.ny-1,p.ny-1), (T)1., Array<T,2>(p.lid,(T)0.));
    } else {
        boundary = 0;
        lattice.periodicity().toggleAll(true);
        const T pi = std::acos((T)-1.);
        for (plint x=0; x<p.nx; ++x) for (plint y=0; y<p.ny; ++y) {
            T ux = p.amplitude*std::sin(2*pi*((T)y+p.phase)/(T)p.ny);
            T uy = (T).5*p.amplitude*std::cos(2*pi*((T)x+2*p.phase)/(T)p.nx);
            T rho = (T)1. + (T).01*std::cos(2*pi*((T)y+p.phase)/(T)p.ny);
            initializeAtEquilibrium(lattice, Box2D(x,x,y,y), rho, Array<T,2>(ux,uy));
        }
    }
    lattice.initialize();
}

static void record(std::ofstream& out, MultiBlockLattice2D<T,DESCRIPTOR>& lattice, plint step) {
    T mass=0, mx=0, my=0, energy=0;
    for (plint y=0; y<lattice.getNy(); ++y) for (plint x=0; x<lattice.getNx(); ++x) {
        Cell<T,DESCRIPTOR>& c=lattice.get(x,y); T rho=c.computeDensity(); Array<T,2> u; c.computeVelocity(u);
        mass += rho; mx += rho*u[0]; my += rho*u[1]; energy += (T).5*rho*(u[0]*u[0]+u[1]*u[1]);
    }
    Cell<T,DESCRIPTOR>& center=lattice.get(lattice.getNx()/2,lattice.getNy()/2);
    Array<T,2> cu; center.computeVelocity(cu);
    out << "S " << step << ' ' << mass << ' ' << mx << ' ' << my << ' ' << energy
        << ' ' << center.computeDensity() << ' ' << cu[0] << ' ' << cu[1] << '\n';
}

int main(int argc, char **argv) {
    try {
        plbInit(&argc,&argv); Parameters p=parse(argc,argv);
        MultiBlockLattice2D<T,DESCRIPTOR> lattice(p.nx,p.ny,new BGKdynamics<T,DESCRIPTOR>(p.omega));
        OnLatticeBoundaryCondition2D<T,DESCRIPTOR>* boundary=0; initialize(lattice,boundary,p);
        std::ofstream out(p.output.c_str(),std::ios::binary|std::ios::trunc);
        if (!out) throw std::runtime_error("cannot open output");
        out << std::setprecision(17) << "PALABOS_APPLICATION_V1 " << p.family << ' '
            << p.nx << ' ' << p.ny << ' ' << p.steps << '\n';
        plint stride=std::max((plint)1,p.steps/(plint)10); record(out,lattice,0);
        for (plint step=1; step<=p.steps; ++step) {
            lattice.collideAndStream();
            if (step%stride==0 || step==p.steps) record(out,lattice,step);
        }
        out << "F\n";
        for (plint y=0; y<p.ny; ++y) for (plint x=0; x<p.nx; ++x) {
            Cell<T,DESCRIPTOR>& c=lattice.get(x,y); Array<T,2> u; c.computeVelocity(u);
            out << x << ' ' << y << ' ' << c.computeDensity() << ' ' << u[0] << ' ' << u[1] << '\n';
        }
        out << "END\n"; out.close(); delete boundary;
        return out ? 0 : 2;
    } catch (std::exception const& e) { std::cerr << e.what() << '\n'; return 2; }
}
