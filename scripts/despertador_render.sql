-- Despertador de la API de Render (puesto el 2026-12-06 en el proyecto Supabase "Manarey").
--
-- Render (plan gratis) apaga el servidor tras 15 minutos sin visitas y tarda
-- ~40 segundos en volver. Supabase le pega a /health cada 5 minutos y así no
-- se duerme nunca. /health además deja armada la lista de stock de la app.
--
-- Ojo: Render da 750 horas gratis por mes y un mes tiene como mucho 744. Si
-- algún día se agrega OTRO servicio gratis en Render, se pasan y Render apaga
-- todo hasta el mes siguiente.

create extension if not exists pg_net with schema extensions;

select cron.unschedule(jobid) from cron.job where jobname = 'despertar-render';

select cron.schedule(
  'despertar-render',
  '*/5 * * * *',
  $$ select net.http_get(
       url := 'https://manarey-api.onrender.com/health',
       timeout_milliseconds := 60000
     ) $$
);

-- Ver si anda (las últimas veces que corrió):
--   select status, start_time from cron.job_run_details d join cron.job j using (jobid)
--   where j.jobname = 'despertar-render' order by start_time desc limit 5;
--   select id, status_code, created from net._http_response order by id desc limit 5;
--
-- Sacarlo:
--   select cron.unschedule('despertar-render');
