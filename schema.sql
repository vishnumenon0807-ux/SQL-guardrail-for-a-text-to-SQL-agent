-- Demo database. Run with: psql -U postgres -d guardrail_demo -f schema.sql
DROP TABLE IF EXISTS enrollments, courses, students, departments, user_accounts;

CREATE TABLE departments (dept_id INT PRIMARY KEY, name TEXT NOT NULL);
CREATE TABLE students (
    student_id INT PRIMARY KEY, name TEXT NOT NULL,
    dept_id INT REFERENCES departments, year INT, cgpa NUMERIC(4, 2),
    phone TEXT  -- restricted column: the guardrail blocks any query that reads it
);
CREATE TABLE courses (
    course_id INT PRIMARY KEY, code TEXT NOT NULL, title TEXT NOT NULL,
    credits INT, dept_id INT REFERENCES departments
);
CREATE TABLE enrollments (
    student_id INT REFERENCES students, course_id INT REFERENCES courses,
    semester TEXT, grade CHAR(1), PRIMARY KEY (student_id, course_id)
);
-- The restricted table. The guardrail blocks every query that touches it.
CREATE TABLE user_accounts (username TEXT PRIMARY KEY, password_hash TEXT, role TEXT);

INSERT INTO departments VALUES (1, 'Computer Science'), (2, 'Electronics'), (3, 'Mechanical');
INSERT INTO students VALUES
    (1, 'Aarav Nair', 1, 3, 8.91, '000-000-0001'), (2, 'Diya Sharma', 1, 2, 9.24, '000-000-0002'),
    (3, 'Kabir Rao', 1, 3, 7.45, '000-000-0003'), (4, 'Meera Iyer', 2, 1, 8.10, '000-000-0004'),
    (5, 'Rohan Das', 2, 4, 6.88, '000-000-0005'), (6, 'Sara Thomas', 3, 2, 8.67, '000-000-0006'),
    (7, 'Tanvi Gupta', 3, 3, 7.92, '000-000-0007'), (8, 'Zaid Khan', 1, 1, 9.02, '000-000-0008');
INSERT INTO courses VALUES
    (1, 'CS301', 'Database Systems', 4, 1), (2, 'CS306', 'Artificial Intelligence', 3, 1),
    (3, 'EC210', 'Digital Circuits', 4, 2), (4, 'ME150', 'Thermodynamics', 3, 3);
INSERT INTO enrollments VALUES
    (1, 1, 'Fall 2026', 'A'), (1, 2, 'Fall 2026', 'B'), (2, 1, 'Fall 2026', 'S'), (3, 2, 'Fall 2026', 'C'),
    (4, 3, 'Fall 2026', 'A'), (5, 3, 'Fall 2026', 'D'), (6, 4, 'Fall 2026', 'A'), (7, 4, 'Fall 2026', 'B'),
    (8, 1, 'Fall 2026', 'A'), (8, 2, 'Fall 2026', 'S');
INSERT INTO user_accounts VALUES ('admin', 'not-a-real-hash', 'admin'), ('registrar', 'not-a-real-hash', 'staff');
