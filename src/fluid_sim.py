import numpy as np
from matplotlib import pyplot as plt
from scipy.spatial import cKDTree
from numba import njit
from matplotlib import animation

# ---------- Classses ------------

class FluidSimulator():
    # Parameters
    dt = 10**-4
    g = 9.82
    gamma = 7
    water_depth = 5
    reference_density = 1000
    B = 200 * g * water_depth * reference_density / gamma
    particle_mass = 10
    particle_spacing = 0.1
    h = 1.3 * particle_spacing

    skin = 0.01
    neighbor_radius = 2 * h + skin

    # Viscousity parameters
    alpha = 0.01
    eta = 0.1 * h

    # Boundary parameters
    exp1 = 4
    exp2 = 2
    repulsion_strength = 5 * g * water_depth

    # Derived parameters
    sound_speed = np.sqrt(gamma * B / reference_density)

    def __init__(self):
        self.positions = None
        self.boundary_positions = None
    

    def initalize_particles(self):
        velocities = np.zeros((self.number_of_fluid_particles, 2))
        densities = self.reference_density * (1 + self.reference_density * self.g * (self.water_depth - self.positions[:, 1]) / self.B)**(1 / self.gamma)
        return velocities, densities
    
    
    def simulate(self, time_to_simulate, fps=30):
        # Simulation initaliztion
        self.number_of_fluid_particles = len(self.positions)
        self.velocities, self.densities = self.initalize_particles()

        self.boundary_tree = cKDTree(self.boundary_positions)
        self.boundary_list = BoundaryNeighborList(self.boundary_tree, self.skin)

        self.neighbor_list = NeighborList(self.skin)

        # Animation parameters
        steps_per_frame = int(1 / (fps * self.dt))
        number_of_frames = int(time_to_simulate * fps)

        saved_positions = [self.positions.copy()]

        # Simulate "number_of_frames" frames between each drawn frame on the animation
        for _ in range(number_of_frames):
            for __ in range(steps_per_frame):
                self.positions, self.velocities, self.densities = self.update()
            saved_positions.append(self.positions.copy())
        
        return saved_positions
    

    def compute_pressure(self, densities):
        return self.B * ((densities / self.reference_density)**self.gamma - 1)


    def compute_acceleration(
        self, positions, velocities, densities, pressures,
        pairs, gradients
        ):

        # Fluid Forces
        accelerations = compute_pair_acceleration(
            positions, velocities, densities, pressures,
            pairs, gradients, self.eta, self.alpha, self.sound_speed,
            self.h, self.particle_mass
        )

        # Gravity Force
        accelerations[:, 1] -= self.g

        # Boundary Forces
        boundary_neighbors = self.boundary_list.get_neighbors(positions, self.particle_spacing)

        for k, nearby in enumerate(boundary_neighbors):
            if len(nearby) == 0:
                continue

            r_vec = positions[k] - self.boundary_tree.data[nearby]
            r = np.linalg.norm(r_vec, axis=1)

            valid = (r > 0) & (r < self.particle_spacing)

            if not np.any(valid):
                continue

            r_vec = r_vec[valid]
            r = r[valid]

            force = (
                self.repulsion_strength
                * ((self.particle_spacing / r)**self.exp1
                - (self.particle_spacing / r)**self.exp2)[:, None]
                * r_vec / r[:, None]**2
            )

            accelerations[k] += np.sum(force, axis=0)

        return accelerations


    def compute_derivatives(self, positions, velocities, densities):
        pairs = self.neighbor_list.get_pairs(positions, self.h)

        gradients = kernel_gradient_numba(positions, pairs, self.h)

        density_change = compute_density_change(
            velocities, pairs, gradients, self.particle_mass
        )

        pressures = self.compute_pressure(densities)

        accelerations = self.compute_acceleration(
            positions, velocities, densities, pressures,
            pairs, gradients
        )

        return velocities, accelerations, density_change


    def update(self):
        # First derivative evaluation
        v1, a1, drho1 = self.compute_derivatives(
            self.positions, self.velocities, self.densities
        )

        # Predictor step
        positions_pred = self.positions + self.dt * v1
        velocities_pred = self.velocities + self.dt * a1
        densities_pred = self.densities + self.dt * drho1

        # Second derivative evaluation
        v2, a2, drho2 = self.compute_derivatives(
            positions_pred, velocities_pred, densities_pred
        )

        # Corrector step
        self.positions += 0.5 * self.dt * (v1 + v2)
        self.velocities += 0.5 * self.dt * (a1 + a2)
        self.densities += 0.5 * self.dt * (drho1 + drho2)

        return self.positions, self.velocities, self.densities

    # --------- Functions for creating particles ----------

    def generate_points(self, p1, p2):
        p1 = np.array(p1)
        p2 = np.array(p2)

        direction = p2 - p1
        distance = np.linalg.norm(direction)
        direction = direction / distance

        t = np.arange(0, distance, self.particle_spacing)
        points = p1 + t[:, None] * direction

        return points
    
    def generate_fluid_grid(self, side_n, offset=np.zeros(2)):
        offset = np.array(offset)
        x = np.linspace(self.particle_spacing, side_n * self.particle_spacing, side_n)
        new_positions = np.array(np.meshgrid(x, x)).T.reshape(-1,2) + offset
        if self.positions is None:
            self.positions = new_positions
        else:
            self.positions = np.vstack([self.positions, new_positions])
        return new_positions


    def add_boundary_line(self, p1, p2):
        new_boundaries = self.generate_points(p1, p2)
        if self.boundary_positions is None:
            self.boundary_positions = new_boundaries
        else:
            self.boundary_positions = np.vstack([self.boundary_positions, new_boundaries])
        return new_boundaries

def animate_simulation(saved_positions, boundary_positions, fps=30):
    fig, ax = plt.subplots()

    fluid_scatter = ax.scatter([], [], s=3)
    boundary_scatter = ax.scatter(boundary_positions[:, 0], boundary_positions[:, 1])

    def animate(frame):
        fluid_scatter.set_offsets(saved_positions[frame][:, :2])
        return fluid_scatter, boundary_scatter

    ani = animation.FuncAnimation(
        fig,
        animate,
        frames=len(saved_positions),
        interval=1000/fps,
        blit=True
    )

    return fig, ax, ani

class NeighborList:

    def __init__(self, skin):
        self.skin = skin
        self.pairs = None
        self.reference_positions = None
        self.rebuild_count = 0

    def rebuild(self, positions, h):
        self.rebuild_count += 1
        tree = cKDTree(positions)

        self.pairs = tree.query_pairs(
            2 * h + self.skin,
            output_type="ndarray"
        )

        self.reference_positions = positions.copy()

    def needs_rebuild(self, positions):
        displacement = np.linalg.norm(
            positions - self.reference_positions,
            axis=1
        )

        return np.max(displacement) > self.skin / 2

    def get_pairs(self, positions, h):
        if (
            self.pairs is None
            or self.needs_rebuild(positions)
        ):
            self.rebuild(positions, h)

        return self.pairs

class BoundaryNeighborList:

    def __init__(self, boundary_tree, skin):
        self.tree = boundary_tree
        self.skin = skin
        self.neighbors = None
        self.reference_positions = None
        self.rebuild_count = 0

    def get_neighbors(self, positions, particle_spacing):
        if self.neighbors is None:
            rebuild = True
        else:
            displacement = np.linalg.norm(
                positions - self.reference_positions,
                axis=1
            )
            rebuild = np.max(displacement) > self.skin / 2

        if rebuild:
            self.rebuild_count += 1
            self.neighbors = self.tree.query_ball_point(
                positions, particle_spacing + self.skin
            )
            self.reference_positions = positions.copy()

        return self.neighbors

# ------------ Numba functions ------------

@njit
def kernel_gradient_numba(positions, pairs, h):

    gradients = np.zeros((len(pairs), 2))

    for k in range(len(pairs)):
        i = pairs[k, 0]
        j = pairs[k, 1]

        dx = positions[i, 0] - positions[j, 0]
        dy = positions[i, 1] - positions[j, 1]

        r = np.sqrt(dx*dx + dy*dy)
        if r == 0:
            continue
        
        q = r / h

        if q < 1:
            fpq = -3*q + 9/4*q*q
        elif q < 2:
            fpq = -3/4*(2-q)**2
        else:
            continue

        dWdr = 10*fpq / (7*np.pi*h**3)

        gradients[k, 0] = dWdr * dx/r
        gradients[k, 1] = dWdr * dy/r

    return gradients

@njit
def compute_pair_acceleration(
    positions, velocities, densities, pressures,
    pairs, gradients, eta, alpha, sound_speed, h, particle_mass
    ):

    accelerations = np.zeros_like(positions)

    for k in range(len(pairs)):
        i = pairs[k, 0]
        j = pairs[k, 1]

        dx = positions[i, 0] - positions[j, 0]
        dy = positions[i, 1] - positions[j, 1]

        dvx = velocities[i, 0] - velocities[j, 0]
        dvy = velocities[i, 1] - velocities[j, 1]

        r_squared = dx*dx + dy*dy
        dotp = dvx*dx + dvy*dy

        viscous_force = 0.0

        if dotp < 0:
            mu = h * dotp / (r_squared + eta**2)

            mean_density = (
                densities[i] + densities[j]
            ) / 2

            viscous_force = (
                -alpha * sound_speed * mu / mean_density
            )

        p1 = pressures[i] / densities[i]**2
        p2 = pressures[j] / densities[j]**2

        coefficient = particle_mass * (
            p1 + p2 + viscous_force
        )

        ax = -coefficient * gradients[k, 0]
        ay = -coefficient * gradients[k, 1]

        accelerations[i, 0] += ax
        accelerations[i, 1] += ay

        accelerations[j, 0] -= ax
        accelerations[j, 1] -= ay

    return accelerations

@njit
def compute_density_change(velocities, pairs, gradients, particle_mass):

    density_change = np.zeros(len(velocities))

    for k in range(len(pairs)):
        i = pairs[k, 0]
        j = pairs[k, 1]

        dvx = velocities[i, 0] - velocities[j, 0]
        dvy = velocities[i, 1] - velocities[j, 1]

        contribution = particle_mass * (
            dvx * gradients[k, 0]
            + dvy * gradients[k, 1]
        )

        density_change[i] += contribution
        density_change[j] += contribution

    return density_change

if __name__ == "__main__":

    def draw(positions, boundary_positions):
        plt.scatter(positions[:, 0], positions[:, 1])
        plt.scatter(boundary_positions[:, 0], boundary_positions[:, 1])
        plt.show()
        
    simulation = FluidSimulator()
    simulation.generate_fluid_grid(50)
    simulation.add_boundary_line([0, 0], [6, 0])
    simulation.add_boundary_line([0, 0], [0, 6])
    simulation.add_boundary_line([6, 0], [6, 6])
    simulation.add_boundary_line([0, 6], [6, 6])

    saved_positions = simulation.simulate(1)

    draw(simulation.positions, simulation.boundary_positions)
    plt.axis("equal")
    plt.show()
