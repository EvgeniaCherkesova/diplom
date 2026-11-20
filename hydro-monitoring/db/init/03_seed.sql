INSERT INTO role (name) VALUES
    ('Руководитель'),
    ('Сотрудник'),
    ('Аспирант'),
    ('Студент')
ON CONFLICT DO NOTHING;

INSERT INTO units (name) VALUES
    ('мг/л'),
    ('мкг/л'),
    ('°C'),
    ('ед. pH'),
    ('см'),
    ('м³/с')
ON CONFLICT DO NOTHING;

INSERT INTO methods (name) VALUES
    ('Полевой замер'),
    ('Титриметрия'),
    ('Фотометрия'),
    ('Гранулометрия'),
    ('Ручной сбор макрозообентоса')
ON CONFLICT DO NOTHING;

INSERT INTO parameters (name, pdk_limit) VALUES
    ('pH', NULL),
    ('Растворённый кислород', NULL),
    ('Нитраты', 45),
    ('Температура воды', NULL)
ON CONFLICT DO NOTHING;

INSERT INTO taxa (name) VALUES
    ('Chironomidae'),
    ('Ephemeroptera'),
    ('Gammarus lacustris')
ON CONFLICT DO NOTHING;
