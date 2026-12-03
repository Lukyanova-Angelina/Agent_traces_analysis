import pandas as pd
from sqlalchemy import create_engine
import os

# 1. Конфигурация подключения (лучше вынести в .env, но для теста так)
DB_URL = "postgresql://ata_logs:meow2006@localhost:5432/ata_logs_import"

class TaxonomyMapper:
    """Класс для классификации действий по фреймворку CoALA и нашим категориям"""
    @staticmethod
    def map_to_category(tool_name):
        if pd.isna(tool_name): return "Unknown"
        tool_name = str(tool_name)
        
        code_os = ['exec', 'bash', 'terminal', 'execute_code', 'run_command', 'run_script', 'process']
        if tool_name in code_os: return "Code & OS"
        
        file_sys = ['read', 'write', 'edit', 'patch', 'apply_patch', 'read_file', 'write_file', 'list_files', 'glob', 'grep', 'search_files', 'dir_list']
        if tool_name in file_sys or tool_name.startswith('filesystem_'): return "File System"
        
        office = ['office_officecli']
        if tool_name in office or tool_name.startswith('excel_') or tool_name.startswith('docx_'): return "Office MCP"
        
        meta = ['task', 'todo', 'todowrite', 'update_plan', 'update_goal', 'sessions_spawn', 'sessions_yield', 'sessions_send', 'sessions_history', 'subagents', 'delegate_task', 'skill', 'skill_view', 'skill_manage', 'skills_list', 'verify_and_record', 'task_acceptance_review']
        if tool_name in meta: return "Agent Meta"
        
        web_vision = ['vision_analyze', 'image', 'ocr_pdf', 'view_image']
        if tool_name in web_vision or tool_name.startswith('browser_') or tool_name.startswith('web_'): return "Web & Vision"
        
        return "Other"

    @staticmethod
    def map_to_coala(tool_name):
        """Маппинг в термины CoALA"""
        category = TaxonomyMapper.map_to_category(tool_name)
        if category in ["Code & OS", "File System", "Office MCP"]:
            return "External: Grounding/Tool Use"
        elif category == "Agent Meta":
            return "Internal: Planning"
        elif category == "Web & Vision":
            return "External: Grounding"
        return "Other"

class DataPipeline:
    def __init__(self, db_url):
        self.engine = create_engine(db_url)
        print("Подключение к БД установлено.")

    def fetch_chain_attempts(self):
        """Загружает общую информацию о попытках (без тяжелых логов)"""
        query = """
        SELECT 
            chain_attempt_id, run_id, harness, model_family, 
            task_score, full_pass, status, end_to_end_seconds
        FROM v_chain_attempts
        """
        return pd.read_sql(query, self.engine)

    def fetch_actions(self):
        """Загружает действия и сразу применяет нашу таксономию"""
        # Берем из нашего нового view, но если его нет, используем сырую таблицу
        query = "SELECT chain_attempt_id, step_attempt_id, action FROM NEW_v_action_categories"
        df = pd.read_sql(query, self.engine)
        
        # Применяем маппинг CoALA
        df['coala_type'] = df['action'].apply(TaxonomyMapper.map_to_coala)
        return df

# --- ЗАПУСК ПАЙПЛАЙНА ---
if __name__ == "__main__":
    # Замени пароль в DB_URL перед запуском!
    pipeline = DataPipeline(DB_URL)
    
    # 1. Загружаем данные
    df_attempts = pipeline.fetch_chain_attempts()
    df_actions = pipeline.fetch_actions()
    
    # 2. Аггрегируем фичи по попыткам (сколько раз использовалась каждая категория)
    features = df_actions.groupby(['chain_attempt_id', 'action']).size().unstack(fill_value=0)
    features = features.reset_index()
    
    # 3. Объединяем с результатами
    df_final = df_attempts.merge(features, on='chain_attempt_id', how='left')
    
    print(f"Собрано {len(df_final)} попыток с фичами действий.")
    
    # 4. Сохраняем в CSV для дальнейшего ML
    df_final.to_csv("agent_features_dataset.csv", index=False)
    print("Данные сохранены в agent_features_dataset.csv")